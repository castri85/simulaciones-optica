"""Hardware-free APT packet, unit, lifecycle and motion regressions."""

import ctypes as ct
import struct
import threading
import unittest
from unittest.mock import MagicMock, patch

from zscan.apt import (AptTdcDevice, Tdc001Stage, FtdiTransport, AptCleanupError,
                       COUNTS_PER_MM, short_packet, data_packet)


class FakeController:
    """Speak the relevant DC-servo replies without accessing native libraries."""

    def __init__(self, model=b"TDC001", serial=0x83000001):
        self.model, self.serial = model, serial
        self.position = 2 * COUNTS_PER_MM
        self.bits = 0x80000000
        self.sent = []
        self.closed = 0

    def open(self, serial):
        self.opened = serial

    def close(self):
        self.closed += 1

    def request(self, message, response, channel=1):
        if message == 5:
            return struct.pack("<I8sHI", self.serial, self.model, 0, 0)
        if message == 0x0490:
            return struct.pack("<HiHHI", 1, self.position, 0, 0, self.bits)
        raise AssertionError("Unexpected request")

    def send(self, packet):
        self.sent.append(packet)
        message = struct.unpack_from("<H", packet)[0]
        if message == 0x0443:
            self.position = 0
            self.bits = 0x80000400
        elif message == 0x0453:
            self.position = struct.unpack_from("<i", packet, 8)[0]
        elif message == 0x0465:
            self.bits &= ~0x2F0
        elif message == 0x0210:
            self.bits |= 0x80000000


class AptDeviceTests(unittest.TestCase):
    def test_connection_only_reads_and_uses_millimetres(self):
        transport = FakeController()
        device = AptTdcDevice(transport)
        position, bits = device.open("83820076")
        self.assertEqual(position, 2.0)
        self.assertEqual(transport.sent, [])
        device.close_device(1)
        self.assertEqual(transport.closed, 1)

    def test_wrong_model_is_closed_and_ftdi_serial_selects_device(self):
        transport = FakeController(model=b"KDC101")
        device = AptTdcDevice(transport)
        with self.assertRaisesRegex(RuntimeError, "Expected a TDC001"):
            device.open("83820076")
        self.assertEqual(transport.closed, 1)
        self.assertEqual(transport.sent, [])

        # The USB FTDI serial selects the physical controller; older firmware
        # may report a separate APT serial in MGMSG_HW_GET_INFO.
        transport = FakeController(serial=0x83000001)
        device = AptTdcDevice(transport)
        device.open("83820076")
        self.assertEqual(transport.opened, "83820076")
        device.close_device(1)
        self.assertEqual(transport.closed, 1)

    def test_status_timeout_on_open_closes_transport(self):
        transport = FakeController()
        original = transport.request
        def request(message, *args, **kwargs):
            if message == 0x0490:
                raise TimeoutError("USB disconnected")
            return original(message, *args, **kwargs)
        transport.request = request
        with self.assertRaises(TimeoutError):
            AptTdcDevice(transport).open("83820076")
        self.assertEqual(transport.closed, 1)

    def test_status_channel_and_length_are_validated(self):
        for payload in (b"bad", struct.pack("<HiHHI", 2, 0, 0, 0, 0)):
            transport = MagicMock()
            transport.request.return_value = payload
            with self.assertRaisesRegex(RuntimeError, "payload/channel"):
                AptTdcDevice(transport).read_status(1)

    def test_absolute_move_packet_and_stop_modes(self):
        transport = FakeController()
        device = AptTdcDevice(transport)
        device.move_start(1, 12.5)
        self.assertEqual(transport.sent[-1],
                         bytes.fromhex("53 04 06 00 d0 01 01 00 00 8b 06 00"))
        self.assertEqual(device.read_status(1)[0], 12.5)
        device.stop(1, immediate=True)
        self.assertEqual(transport.sent[-1], bytes.fromhex("65 04 01 01 50 01"))
        device.stop(1, immediate=False)
        self.assertEqual(transport.sent[-1], bytes.fromhex("65 04 01 02 50 01"))

    def test_home_move_cancel_and_cleanup_use_existing_policy(self):
        transport = FakeController()
        device = AptTdcDevice(transport)
        stage = Tdc001Stage(device_factory=lambda: device)
        stage.open("83820076")
        with self.assertRaisesRegex(RuntimeError, "Home"):
            stage.move_to(3)
        stage.home()
        self.assertTrue(stage.status().homed)
        self.assertAlmostEqual(stage.move_to(3).position_mm, 3)
        with self.assertRaises(ValueError):
            stage.move_to(50.1)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            stage.move_to(4, cancel_event=cancel)
        self.assertFalse(stage.status().homed)
        stage.close()
        self.assertEqual(transport.closed, 1)
        stage.close()
        self.assertEqual(transport.closed, 1)

    def test_fault_bits_block_home_and_no_motion_is_sent(self):
        transport = FakeController()
        transport.bits |= 0x40000000
        stage = Tdc001Stage(device_factory=lambda: AptTdcDevice(transport))
        stage.open("83820076")
        with self.assertRaisesRegex(RuntimeError, "Cannot home"):
            stage.home()
        self.assertEqual(transport.sent, [])
        stage.close()


class AptTransportTests(unittest.TestCase):
    def transport(self, reply):
        transport = FtdiTransport.__new__(FtdiTransport)
        transport.lock = threading.RLock()
        transport.handle = ct.c_void_p(1)
        transport.serial = "83820076"
        transport._heartbeat_error = None
        transport._heartbeat_stop = threading.Event()
        transport._heartbeat = None
        pending = bytearray(reply)
        packets = []
        def call(name, *args):
            if name == "FT_Write":
                packets.append(args[1])
                args[3]._obj.value = len(args[1])
            elif name == "FT_Read":
                # Deliberately fragment replies across USB reads.
                count = min(len(pending), args[2], 3)
                if not count:
                    raise TimeoutError("No more mock USB bytes")
                ct.memmove(args[1], bytes(pending[:count]), count)
                del pending[:count]
                args[3]._obj.value = count
            elif name != "FT_Close":
                raise AssertionError(name)
        transport._call = call
        return transport, packets

    def reply(self, message, payload):
        return struct.pack("<HHBB", message, len(payload), 0x81, 0x50) + payload

    def test_dc_status_is_acknowledged_before_and_after_request(self):
        payload = struct.pack("<HiHHI", 1, 34304, 0, 0, 0x80000400)
        transport, packets = self.transport(self.reply(0x0491, payload))
        self.assertEqual(transport.request(0x0490, 0x0491), payload)
        self.assertEqual(packets, [short_packet(0x0492), short_packet(0x0490, 1),
                                   short_packet(0x0492)])

    def test_completion_notification_does_not_replace_requested_reply(self):
        completed = struct.pack("<HiHHI", 1, 0, 0, 0, 0x80000400)
        hardware = struct.pack("<I8sHI", 83820076, b"TDC001", 0, 0)
        transport, packets = self.transport(self.reply(0x0464, completed) +
                                            self.reply(0x0006, hardware))
        self.assertEqual(transport.request(5, 6, channel=0), hardware)
        self.assertIn(short_packet(0x0492), packets[2:])

    def test_controller_error_is_preserved(self):
        transport, packets = self.transport(self.reply(0x0081,
            struct.pack("<HH", 0x0453, 4) + b"Invalid move\0"))
        with self.assertRaisesRegex(RuntimeError, "Invalid move"):
            transport.request(0x0490, 0x0491)
        self.assertNotIn(short_packet(0x0443, 1), packets)

    def test_oversized_packet_rejected_and_close_always_releases_handle(self):
        transport, packets = self.transport(bytes.fromhex("91 04 01 10 81 00"))
        with self.assertRaisesRegex(RuntimeError, "packet length"):
            transport.request(0x0490, 0x0491)
        transport.close()
        self.assertFalse(transport.handle.value)

    def test_heartbeat_only_sends_ack_and_stops_on_close(self):
        transport, packets = self.transport(b"")
        thread = threading.Thread(target=transport._keep_alive)
        transport._heartbeat = thread
        thread.start()
        try:
            threading.Event().wait(0.65)
            self.assertGreaterEqual(len(packets), 1)
            self.assertTrue(all(packet == short_packet(0x0492) for packet in packets))
        finally:
            transport.close()
        self.assertFalse(thread.is_alive())

    def test_native_close_failure_cannot_keep_heartbeat_running(self):
        transport, packets = self.transport(b"")
        transport._call = MagicMock(side_effect=RuntimeError("USB failure"))
        with self.assertRaisesRegex(AptCleanupError, "Close failed"):
            transport.close()
        self.assertTrue(transport._heartbeat_stop.is_set())
        self.assertFalse(transport.handle.value)
