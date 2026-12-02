"""Check runtime selection and isolation for standalone Python and Anaconda."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from zscan.runtime import validate_runtime


class RuntimeTests(unittest.TestCase):
    def test_selected_runtime_uses_its_own_root(self):
        self.assertEqual(validate_runtime(), Path(sys.executable).resolve().parent)

    def test_other_python_versions_are_rejected(self):
        with patch.object(sys, "version_info", (3, 9, 5)):
            with self.assertRaisesRegex(RuntimeError, "Python 3.10"):
                validate_runtime()

    def test_appdata_prefix_is_rejected(self):
        with patch.object(sys, "prefix", r"C:\Users\operator\AppData\Local\Python310"):
            with self.assertRaisesRegex(RuntimeError, "AppData"):
                validate_runtime()

    def test_external_library_redirect_is_rejected(self):
        with patch.object(os, "__file__", r"C:\external_python\Lib\os.py"):
            with self.assertRaisesRegex(RuntimeError, "own complete installation"):
                validate_runtime()

    def test_environment_and_user_site_isolation_are_required(self):
        with patch.object(sys, "flags", SimpleNamespace(ignore_environment=0, no_user_site=0)):
            with self.assertRaisesRegex(RuntimeError, "-E -s"):
                validate_runtime()
