"""Shared device and measurement data contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np


@dataclass(frozen=True)
class CameraDescriptor:
    serial: str
    model: str


@dataclass(frozen=True)
class CameraSettings:
    serial: str
    model: str
    width: int
    height: int
    bit_depth: int
    exposure_ms: float
    gain_db: float


@dataclass(frozen=True)
class CameraControls:
    settings: CameraSettings
    exposure_min_ms: float
    exposure_max_ms: float
    gain_min_db: float
    gain_max_db: float
    gain_supported: bool


@dataclass(frozen=True)
class Frame:
    pixels: np.ndarray
    captured_at: datetime
    settings: CameraSettings


@dataclass(frozen=True)
class StageDescriptor:
    serial: str
    model: str


@dataclass(frozen=True)
class StageStatus:
    serial: str
    position_mm: float
    homed: bool
    moving: bool
    faulted: bool
    status_bits: int | None = None
    details: str = ""
