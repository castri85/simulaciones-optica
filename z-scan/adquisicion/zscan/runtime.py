"""Validate the standalone Python 3.10 or an Anaconda environment."""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path


def validate_runtime() -> Path:
    """Check Python version, installation integrity and isolated startup flags."""
    executable = Path(sys.executable).resolve()
    prefix = Path(sys.prefix).resolve()
    library = Path(os.__file__).resolve()
    if any("appdata" in [part.casefold() for part in path.parts]
           for path in (executable, prefix, library)):
        raise RuntimeError("AppData Python or redirected standard libraries are excluded.")
    is_conda = (prefix / "conda-meta").is_dir()
    if is_conda and sys.version_info[:2] < (3, 10):
        raise RuntimeError("Anaconda requires Python 3.10 or newer.")
    if not is_conda and sys.version_info[:2] != (3, 10):
        raise RuntimeError("Use standalone Python 3.10 or Anaconda with Python 3.10 or newer.")
    if prefix != executable.parent or not library.is_relative_to(prefix):
        raise RuntimeError("Python must use its own complete installation and standard library.")
    if not sys.flags.ignore_environment or not sys.flags.no_user_site:
        raise RuntimeError("Start Python with -E -s to ignore environment and user-package redirects.")
    return prefix


def check_dependencies() -> None:
    """Import the exact packages used by the GUI and real-camera wrapper."""
    prefix = validate_runtime()
    import tkinter
    import numpy
    import matplotlib
    import PIL
    import thorlabs_tsi_sdk
    from thorlabs_tsi_sdk import tl_camera
    # Importing the wrapper does not initialize its SDK or open any hardware.
    for module in (numpy, matplotlib, PIL, thorlabs_tsi_sdk):
        path = Path(module.__file__).resolve()
        if not path.is_relative_to(prefix):
            raise RuntimeError(f"{module.__name__} must be installed in {prefix}, found {path}")
    print(f"Selected Python: {sys.executable}")
    print(f"Version: {sys.version.split()[0]} | Architecture: {struct.calcsize('P') * 8}-bit")
    print(f"Standard library: {Path(os.__file__).resolve()}")
    print(f"NumPy {numpy.__version__} | Matplotlib {matplotlib.__version__} | Pillow {PIL.__version__} | Tk {tkinter.TkVersion}")
    print(f"Thorlabs SDK: {thorlabs_tsi_sdk.__file__}")
