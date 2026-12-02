"""TDC001 APT/USB backend using the installed FTDI driver, not XA.

Protocol: Thorlabs APT Communications Protocol (DC-servo messages). Only
information/status, Enable, Home, absolute Move, Stop and status ACK are used.
No PID, velocity, travel, actuator selection or EEPROM parameters are written.
The stage profile is explicitly MTS50-Z8: 34304 encoder counts/mm, 0–50 mm.
"""

from __future__ import annotations

import ctypes as ct
import logging
import os
import struct
import threading
import time
from pathlib import Path

from .models import StageDescriptor, StageStatus
from .stage import XaLinearStage, _MOVING_BITS, _HOMED_BIT


DEFAULT_TDC_SERIAL = "83820076"
TDC_BACKEND = "TDC001 / APT"
XA_BACKEND = "KDC101 / XA"
COUNTS_PER_MM = 34304
_LOGGER = logging.getLogger("zscan.stage")
# TDC001 uses the controller ERROR flag. Bits such as POSITIONERROR (0x4000)
# belong to other controllers and are explicitly inapplicable to TDC001.
_FAULT_MASK = 0x40000000
_POSITION_TOLERANCE_MM = 0.1
_STATUS_NAMES = {
    1: "forward hard limit", 2: "reverse hard limit",
    4: "forward soft limit", 8: "reverse soft limit",
    0x10: "moving forward", 0x20: "moving reverse",
    0x40: "jogging forward", 0x80: "jogging reverse",
    0x100: "motor connected", 0x200: "homing", 0x400: "homed",
    0x10000: "channel connected", 0x40000: "channel enabled",
    0x10000000: "power OK", 0x40000000: "controller error",
    0x80000000: "enabled",
}


class AptCleanupError(RuntimeError):
    """The native USB handle could not be confirmed closed; restart is required."""


def status_details(bits: int) -> str:
    names = [name for mask, name in _STATUS_NAMES.items() if bits & mask]
    return f"{', '.join(names) or 'stationary'}; APT status bits 0x{bits:08X}"


def short_packet(message: int, param1: int = 0, param2: int = 0) -> bytes:
    return struct.pack("<HBBBB", message, param1, param2, 0x50, 0x01)


def data_packet(message: int, payload: bytes) -> bytes:
    return struct.pack("<HHBB", message, len(payload), 0xD0, 0x01) + payload


class FtdiTransport:
    """One architecture-matched handle, serialized packet conversations."""

    def __init__(self):
        if os.name != "nt":
            raise OSError("The installed Thorlabs FTDI transport requires Windows.")
        bits = struct.calcsize("P") * 8
        base = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        path = base / "Thorlabs XA" / "Drivers" / "USB"
        path /= "amd64/ftd2xx64.dll" if bits == 64 else "i386/ftd2xx.dll"
        self.dll = ct.WinDLL(str(path))
        self.handle = ct.c_void_p()
        self.lock = threading.RLock()
        self.serial = ""
        self._heartbeat_stop = threading.Event()
        self._heartbeat = None
        self._heartbeat_error = None
        signatures = {
            "FT_CreateDeviceInfoList": [ct.POINTER(ct.c_uint32)],
            "FT_GetDeviceInfoDetail": [ct.c_uint32, ct.POINTER(ct.c_uint32),
                ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_uint32),
                ct.POINTER(ct.c_uint32), ct.c_void_p, ct.c_void_p,
                ct.POINTER(ct.c_void_p)],
            "FT_OpenEx": [ct.c_void_p, ct.c_uint32, ct.POINTER(ct.c_void_p)],
            "FT_Close": [ct.c_void_p],
            "FT_SetBaudRate": [ct.c_void_p, ct.c_uint32],
            "FT_SetDataCharacteristics": [ct.c_void_p, ct.c_uint8, ct.c_uint8, ct.c_uint8],
            "FT_SetFlowControl": [ct.c_void_p, ct.c_uint16, ct.c_uint8, ct.c_uint8],
            "FT_SetRts": [ct.c_void_p],
            "FT_SetTimeouts": [ct.c_void_p, ct.c_uint32, ct.c_uint32],
            "FT_Purge": [ct.c_void_p, ct.c_uint32],
            "FT_Read": [ct.c_void_p, ct.c_void_p, ct.c_uint32, ct.POINTER(ct.c_uint32)],
            "FT_Write": [ct.c_void_p, ct.c_void_p, ct.c_uint32, ct.POINTER(ct.c_uint32)],
        }
        for name, arguments in signatures.items():
            function = getattr(self.dll, name)
            function.argtypes = arguments
            function.restype = ct.c_uint32

    def _call(self, name, *arguments):
        result = int(getattr(self.dll, name)(*arguments))
        if result:
            _LOGGER.error("FTDI failure operation=%s code=%s serial=%s", name, result, self.serial)
            raise RuntimeError(f"{name} failed (FTDI {result}). Close APT/Kinesis and other motor applications.")

    def list_devices(self) -> list[StageDescriptor]:
        """Enumerate USB descriptors only; never open or enable a device."""
        count = ct.c_uint32()
        self._call("FT_CreateDeviceInfoList", ct.byref(count))
        devices = []
        for index in range(count.value):
            values = [ct.c_uint32() for _ in range(4)]
            serial, description, handle = ct.create_string_buffer(16), ct.create_string_buffer(64), ct.c_void_p()
            self._call("FT_GetDeviceInfoDetail", index, *(ct.byref(v) for v in values),
                       serial, description, ct.byref(handle))
            number = serial.value.decode("ascii", errors="replace")
            if len(number) == 8 and number.isdigit() and number.startswith("83"):
                devices.append(StageDescriptor(number, "TDC001 / APT"))
        return devices

    def open(self, serial: str):
        with self.lock:
            if self.handle.value:
                raise RuntimeError("Close the existing FTDI handle before reconnecting.")
            self.serial = serial
            _LOGGER.info("APT open serial=%s", serial)
            self._call("FT_OpenEx", ct.create_string_buffer(serial.encode("ascii")),
                       1, ct.byref(self.handle))
            try:
                self._call("FT_SetBaudRate", self.handle, 115200)
                self._call("FT_SetDataCharacteristics", self.handle, 8, 0, 0)
                # Thorlabs APT uses RTS/CTS hardware handshaking. Keep it enabled
                # for legacy TDC001 instead of the newer USB no-flow convention.
                self._call("FT_SetFlowControl", self.handle, 0x100, 0, 0)
                time.sleep(0.05)
                self._call("FT_Purge", self.handle, 3)
                time.sleep(0.05)
                self._call("FT_SetRts", self.handle)
                self._call("FT_SetTimeouts", self.handle, 100, 1000)
                self._heartbeat_error = None
                self._heartbeat_stop.clear()
                # A dedicated ACK-only thread keeps USB communication alive even
                # during long camera exposures. It shares the packet lock and
                # never sends Home, Move, Enable or parameter-setting commands.
                self._heartbeat = threading.Thread(target=self._keep_alive,
                                                   name="apt-ack", daemon=True)
                self._heartbeat.start()
            except BaseException:
                self.close()
                raise

    def close(self):
        self._heartbeat_stop.set()
        try:
            with self.lock:
                if self.handle.value:
                    try:
                        self._call("FT_Close", self.handle)
                        _LOGGER.info("APT closed serial=%s", self.serial)
                    except Exception as exc:
                        raise AptCleanupError(f"Close failed: {exc}") from exc
                    finally:
                        self.handle = ct.c_void_p()
        finally:
            if self._heartbeat is not None and self._heartbeat is not threading.current_thread():
                self._heartbeat.join(timeout=1)
                self._heartbeat = None

    def _keep_alive(self):
        while not self._heartbeat_stop.wait(0.5):
            try:
                with self.lock:
                    if self.handle.value and not self._heartbeat_stop.is_set():
                        self.send(short_packet(0x0492))
            except Exception as exc:
                self._heartbeat_error = exc
                _LOGGER.exception("APT USB keep-alive failed")
                return

    def send(self, packet: bytes):
        with self.lock:
            if not self.handle.value:
                raise RuntimeError("APT USB connection is closed.")
            if self._heartbeat_error is not None:
                raise RuntimeError(f"APT USB keep-alive failed: {self._heartbeat_error}")
            message = struct.unpack_from("<H", packet)[0]
            # Status requests/ACKs occur frequently; log motion, enable and identity.
            if message not in (0x0490, 0x0492):
                _LOGGER.info("APT request serial=%s packet=%s", self.serial, packet.hex(" "))
            written = ct.c_uint32()
            self._call("FT_Write", self.handle, packet, len(packet), ct.byref(written))
            if written.value != len(packet):
                raise RuntimeError("Incomplete APT packet write.")

    def _read_exact(self, count: int, deadline: float) -> bytes:
        result = bytearray()
        while len(result) < count:
            if time.monotonic() >= deadline:
                raise TimeoutError("TDC001 did not return a complete APT response.")
            buffer = ct.create_string_buffer(count - len(result))
            copied = ct.c_uint32()
            self._call("FT_Read", self.handle, buffer, len(buffer), ct.byref(copied))
            result.extend(buffer.raw[:copied.value])
        return bytes(result)

    def request(self, message: int, response: int, channel: int = 1) -> bytes:
        with self.lock:
            # USB DC status ACK must be sent regularly. Every request renews it,
            # and each status/end-of-move reply is acknowledged before reuse.
            self.send(short_packet(0x0492))
            self.send(short_packet(message, channel))
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                header = self._read_exact(6, deadline)
                received = struct.unpack_from("<H", header)[0]
                # APT endpoint bytes vary on legacy USB controllers; message type
                # and the data flag determine packet framing. Retain raw endpoints
                # for the hardware log instead of rejecting a valid TDC001 reply.
                length = struct.unpack_from("<H", header, 2)[0] if header[4] & 0x80 else 0
                if length > 4096:
                    _LOGGER.error("Invalid APT header serial=%s bytes=%s", self.serial, header.hex(" "))
                    raise RuntimeError(f"Invalid APT packet length: {header.hex(' ')}.")
                payload = self._read_exact(length, deadline) if length else b""
                _LOGGER.debug("APT response serial=%s header=%s payload_bytes=%s",
                              self.serial, header.hex(" "), length)
                if received in (0x0491, 0x0464, 0x0466, 0x0444):
                    self.send(short_packet(0x0492))
                    if received != 0x0491:
                        _LOGGER.info("APT motion reply message=0x%04X payload=%s", received, payload.hex(" "))
                if received in (0x0080, 0x0081):
                    notes = payload[4:].rstrip(b"\0").decode("ascii", errors="replace")
                    _LOGGER.error("APT controller response header=%s payload=%s", header.hex(), payload.hex())
                    raise RuntimeError(f"TDC001 APT error 0x{received:04X}: {notes or payload.hex() or header.hex()}")
                if received == response:
                    return payload
                # Completion/status notifications may arrive before the requested reply.
                _LOGGER.debug("APT unsolicited message 0x%04X", received)
            raise TimeoutError(f"TDC001 missing APT response 0x{response:04X}.")


class AptTdcDevice:
    """APT methods matching the established, hardware-independent motion policy."""

    def __init__(self, transport=None):
        self.transport = transport or FtdiTransport()
        self._last_status = None

    def open(self, serial: str):
        self.transport.open(serial)
        try:
            hardware = self.transport.request(0x0005, 0x0006, channel=0)
            if len(hardware) < 18:
                raise RuntimeError("Truncated APT hardware information.")
            # APT serials are packed as eight hexadecimal digits (e.g. 0x83000001),
            # while FTDI enumeration exposes the USB serial string separately.
            number = f"{struct.unpack_from('<I', hardware)[0]:08X}"
            model = hardware[4:12].rstrip(b"\0 ").decode("ascii", errors="replace")
            if model.upper() != "TDC001":
                raise RuntimeError(f"Expected a TDC001, received {model} {number}.")
            if number != serial:
                # FT_OpenEx selected the exact FTDI USB serial. Some legacy APT
                # firmware reports a different protocol serial in MGMSG_HW_GET_INFO.
                _LOGGER.warning("APT info serial differs from selected FTDI serial: reported=%s selected=%s",
                                number, serial)
            _LOGGER.info("APT verified model=%s APT-serial=%s FTDI-serial=%s; profile=MTS50-Z8 counts/mm=%s",
                         model, number, serial, COUNTS_PER_MM)
            return self.read_status(1)
        except BaseException:
            _LOGGER.exception("TDC001 identity/status open failed for serial=%s", serial)
            self.transport.close()
            raise

    def read_status(self, handle):
        payload = self.transport.request(0x0490, 0x0491)
        if len(payload) != 14 or struct.unpack_from("<H", payload)[0] != 1:
            raise RuntimeError("Invalid TDC001 DC status payload/channel.")
        channel, position, velocity, reserved, bits = struct.unpack("<HiHHI", payload)
        state = position, bits
        if state != self._last_status:
            _LOGGER.info("APT status raw=%s position_mm=%.9f bits=0x%08X %s",
                         position, position / COUNTS_PER_MM, bits, status_details(bits))
            self._last_status = state
        return position / COUNTS_PER_MM, bits

    def _enable_if_needed(self):
        position, bits = self.read_status(1)
        if bits & (_FAULT_MASK | _MOVING_BITS):
            raise RuntimeError("TDC001 is moving or faulted: " + status_details(bits))
        if not bits & 0x80000000:
            self.transport.send(short_packet(0x0210, 1, 1))

    def home_start(self, handle):
        self._enable_if_needed()
        self.transport.send(short_packet(0x0443, 1))

    def move_start(self, handle, position_mm):
        self._enable_if_needed()
        counts = round(position_mm * COUNTS_PER_MM)
        _LOGGER.info("APT absolute move target_mm=%.9f counts=%s", position_mm, counts)
        self.transport.send(data_packet(0x0453, struct.pack("<Hi", 1, counts)))

    def stop(self, handle, *, immediate):
        self.transport.send(short_packet(0x0465, 1, 1 if immediate else 2))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if not self.read_status(handle)[1] & _MOVING_BITS:
                return
            time.sleep(0.05)
        raise TimeoutError("TDC001 STOP could not be confirmed within 5 seconds.")

    def close_device(self, handle):
        self.transport.close()

    def shutdown(self):
        # No process-wide APT/XA SDK is started. Closing releases the USB session.
        return


class Tdc001Stage(XaLinearStage):
    """Reuse tested polling/cancellation/cleanup policy with a distinct APT SDK.

    Inheritance shares motion orchestration only; it never constructs an XA SDK.
    Identity and legacy status decoding are overridden explicitly.
    """

    def __init__(self, device_factory=AptTdcDevice):
        super().__init__()
        self._device_factory = device_factory

    def open(self, serial: str = DEFAULT_TDC_SERIAL) -> StageStatus:
        if len(serial) != 8 or not serial.isdigit() or not serial.startswith("83"):
            raise ValueError("Enter the eight-digit TDC001 serial starting with 83.")
        with self._motion_lock:
            if self._sdk is not None:
                raise RuntimeError("Close the existing TDC001 connection first.")
            device = self._device_factory()
            initial_position, initial_bits = device.open(serial)
            self._sdk, self._handle, self._serial = device, 1, serial
            # The TDC001 reports its encoder homed state directly. Honor that
            # verified controller state so reconnects do not force a second Home.
            self._homed_this_session = bool(initial_bits & _HOMED_BIT)
            self._stop_requested.clear()
            self._stop_failed = False
            try:
                return self.status()
            except BaseException:
                self._sdk, self._handle, self._serial = None, None, ""
                device.close_device(1)
                raise

    def status(self) -> StageStatus:
        device, handle = self._require_open()
        position, bits = device.read_status(handle)
        # Homing deliberately travels to the hardware reference switch and can
        # cross the unreferenced software zero. Use controller faults/limits and
        # the bounded homing timeout during that operation; all later positions
        # must remain within the stage profile, with only encoder-scale slack.
        outside_profile = not -_POSITION_TOLERANCE_MM <= position <= 50.0 + _POSITION_TOLERANCE_MM
        range_is_meaningful = bool(bits & _HOMED_BIT) and not bits & 0x200
        faulted = bool(bits & _FAULT_MASK) or (outside_profile and range_is_meaningful)
        if faulted:
            self._homed_this_session = False
        return StageStatus(self._serial, position,
                           bool(bits & _HOMED_BIT) and self._homed_this_session,
                           bool(bits & _MOVING_BITS), faulted, bits, status_details(bits))


def discover_tdc001_stages() -> list[StageDescriptor]:
    return FtdiTransport().list_devices()
