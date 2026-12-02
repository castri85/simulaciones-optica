"""Preserve native failure evidence without touching real hardware."""

import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from zscan.diagnostics import configure_diagnostics
from zscan.stage import _XaSdk, XaError


class NativeDiagnosticTests(unittest.TestCase):
    def test_failed_stop_records_request_and_native_timeout(self):
        sdk = _XaSdk.__new__(_XaSdk)
        sdk._dll = MagicMock()
        sdk._dll.TLMC_Stop.return_value = 4
        import threading
        sdk._lock = threading.RLock()
        logger = logging.getLogger("zscan.stage")
        original_level, original_propagate = logger.level, logger.propagate
        with tempfile.TemporaryDirectory() as directory:
            try:
                path = configure_diagnostics(Path(directory))
                with self.assertRaises(XaError):
                    sdk.stop(7, immediate=True)
                contents = path.read_text(encoding="utf-8")
                self.assertIn("Native request TLMC_Stop", contents)
                self.assertIn("arguments=[7, 1, 5000]", contents)
                self.assertIn("Native reply TLMC_Stop result=4", contents)
                sdk._dll.TLMC_Stop.assert_called_once_with(7, 1, 5000)
            finally:
                for handler in list(logger.handlers):
                    handler.close()
                    logger.removeHandler(handler)
                logger.setLevel(original_level)
                logger.propagate = original_propagate
