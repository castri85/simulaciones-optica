"""Keep native command history without changing controller behavior."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .version import APP_VERSION


def configure_diagnostics(directory: Path | None = None) -> Path | None:
    """Start a bounded per-user log; inability to write must not stop cleanup."""
    logger = logging.getLogger("zscan.stage")
    if logger.handlers:
        return None
    directory = directory or Path(
        os.environ.get("ZSCAN_STATE_DIR", str(Path.home() / ".igor_zscan"))
    )
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "stage_commands.log"
        handler = RotatingFileHandler(
            path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
    except OSError as exc:
        print(f"Stage diagnostic log unavailable: {exc}")
        return None
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s PID=%(process)d thread=%(threadName)s %(message)s"
    ))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    # FileHandler flushes each record, including the request before a native call.
    logger.info("Application %s started; native motion is never automatic on connect.", APP_VERSION)
    return path
