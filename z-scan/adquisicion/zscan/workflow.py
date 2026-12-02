"""Hardware independent acquisition sequence for one Z-scan session."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .analysis import Metrics, Normalized, Roi, aggregate_metrics, analyze, make_background, normalize
from .models import Frame, StageStatus
from .storage import SessionStore


class ScanStopped(RuntimeError):
    """Raised after an operator stop request, preserving all saved points."""


@dataclass(frozen=True)
class ScanPlan:
    start_mm: float
    stop_mm: float
    points: int
    frames_per_point: int
    settle_seconds: float
    tolerance_mm: float = 0.005
    move_timeout_seconds: float = 90.0

    def validate(self) -> None:
        values = (self.start_mm, self.stop_mm, self.settle_seconds,
                  self.tolerance_mm, self.move_timeout_seconds)
        if any(not math.isfinite(value) for value in values):
            raise ValueError("Scan parameters must be finite.")
        if not (0.0 <= self.start_mm <= 50.0 and 0.0 <= self.stop_mm <= 50.0):
            raise ValueError("Positions must be between 0 and 50 mm.")
        if self.start_mm == self.stop_mm:
            raise ValueError("Start and end positions must differ.")
        if not (2 <= self.points <= 10000):
            raise ValueError("The number of positions must be between 2 and 10000.")
        if not (1 <= self.frames_per_point <= 100):
            raise ValueError("Frames per position must be between 1 and 100.")
        if not (0 <= self.settle_seconds <= 60):
            raise ValueError("Settling time must be between 0 and 60 seconds.")
        if self.tolerance_mm <= 0 or self.move_timeout_seconds <= 0:
            raise ValueError("Tolerance and timeout must be positive.")

    def positions(self) -> np.ndarray:
        self.validate()
        return np.linspace(self.start_mm, self.stop_mm, self.points)


@dataclass(frozen=True)
class PointResult:
    index: int
    commanded_mm: float
    actual_mm: float
    metrics: Metrics
    normalized: Normalized
    oa_std: float
    ca_std: float
    frame_count: int


def observed_extrema(points: list[PointResult]) -> dict[str, object]:
    """Descriptive OA/CA extrema; no physical model is fitted here."""
    if not points:
        raise ValueError("At least one completed Z position is required")

    def at(point: PointResult, value: float) -> dict[str, float]:
        return {"value": float(value), "z_actual_mm": point.actual_mm,
                "z_commanded_mm": point.commanded_mm}

    oa_min = min(points, key=lambda point: point.normalized.t_oa)
    oa_max = max(points, key=lambda point: point.normalized.t_oa)
    ca_min = min(points, key=lambda point: point.normalized.t_ca)
    ca_max = max(points, key=lambda point: point.normalized.t_ca)
    return {
        "oa": {
            "minimum": at(oa_min, oa_min.normalized.t_oa),
            "maximum": at(oa_max, oa_max.normalized.t_oa),
        },
        "ca": {
            "minimum": at(ca_min, ca_min.normalized.t_ca),
            "maximum": at(ca_max, ca_max.normalized.t_ca),
            "peak_to_valley": float(ca_max.normalized.t_ca - ca_min.normalized.t_ca),
        },
    }


ProgressCallback = Callable[[str, object], None]


class MeasurementWorkflow:
    def __init__(self, camera: object, stage: object, store: SessionStore,
                 roi: Roi, progress: ProgressCallback | None = None) -> None:
        self.camera = camera
        self.stage = stage
        self.store = store
        self.roi = roi
        self.progress = progress or (lambda _kind, _value: None)
        self.background: np.ndarray | None = None
        self.reference_metrics: Metrics | None = None
        self.reference_frame: Frame | None = None
        self.reference_position_mm: float | None = None

    def _settings(self):
        settings = getattr(self.camera, "settings", None)
        if settings is None:
            raise RuntimeError("Connect and configure the camera first.")
        return settings

    @staticmethod
    def _check_stop(stop_event: threading.Event | None) -> None:
        if stop_event is not None and stop_event.is_set():
            raise ScanStopped("Scan stopped by the operator.")

    @classmethod
    def _settle(cls, seconds: float, stop_event: threading.Event | None) -> None:
        deadline = time.monotonic() + seconds
        while True:
            cls._check_stop(stop_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if stop_event is None:
                time.sleep(min(remaining, 0.1))
            else:
                stop_event.wait(min(remaining, 0.1))

    def capture_background(self, count: int = 20, stop_event: threading.Event | None = None) -> np.ndarray:
        """Save the median dark image; stage homing is unrelated to camera calibration."""
        if not (1 <= count <= 100):
            raise ValueError("The number of dark frames must be between 1 and 100.")
        settings = self._settings()
        frames = []
        try:
            if hasattr(self.camera, "set_illumination"):
                self.camera.set_illumination(False)
            for index in range(count):
                self._check_stop(stop_event)
                frame = self.camera.capture(timeout_seconds=10.0)
                frames.append(frame.pixels)
                self.progress("background_frame", frame)
                self.progress("background_progress", (index + 1, count))
        finally:
            if hasattr(self.camera, "set_illumination"):
                self.camera.set_illumination(True)
        background = make_background(frames)
        self._check_stop(stop_event)
        if background.shape != (settings.height, settings.width):
            raise RuntimeError("Background dimensions do not match the camera.")
        self.store.save_background(background, frame_count=count, settings=settings)
        self.background = background
        self.reference_metrics = None
        self.reference_frame = None
        return background

    def capture_reference(self, z_mm: float | None = None, *, settle_seconds: float = 0.5,
                          tolerance_mm: float = 0.005,
                          stop_event: threading.Event | None = None) -> tuple[Frame, Metrics, StageStatus]:
        """Capture here when Z is omitted, or explicitly move to the requested Z.

        Current-position capture works before homing because no motor command is
        sent. The measured position is saved as both requested and actual Z in
        that mode. Automated movement still uses the stage's homing/travel checks.
        """
        if self.background is None:
            raise RuntimeError("Capture background before the reference.")
        capture_mode = "current_position" if z_mm is None else "move_to_z"
        if z_mm is not None and (not math.isfinite(z_mm) or not 0 <= z_mm <= 50):
            raise ValueError("Reference Z must be between 0 and 50 mm.")
        self._check_stop(stop_event)
        try:
            if z_mm is None:
                status = self.stage.status()
                if status.moving or status.faulted or not math.isfinite(status.position_mm):
                    raise RuntimeError("Wait until the stage is stationary and fault-free before capturing.")
                z_mm = status.position_mm
            else:
                status = self.stage.move_to(z_mm, timeout_seconds=90.0,
                                            tolerance_mm=tolerance_mm,
                                            cancel_event=stop_event)
        except InterruptedError as exc:
            raise ScanStopped("Reference positioning stopped.") from exc
        self._settle(settle_seconds, stop_event)
        self._check_stop(stop_event)
        if hasattr(self.camera, "set_z"):
            self.camera.set_z(status.position_mm)
        frame = self.camera.capture(timeout_seconds=10.0)
        self._check_stop(stop_event)
        metrics = analyze(frame.pixels, self.background, self.roi,
                          frame.settings.bit_depth)
        self._check_stop(stop_event)
        self.store.save_reference(frame.pixels, z_commanded=z_mm,
                                  z_actual=status.position_mm,
                                  metrics=metrics, settings=frame.settings,
                                  captured_at=frame.captured_at, capture_mode=capture_mode)
        self.reference_metrics = metrics
        self.reference_frame = frame
        self.reference_position_mm = status.position_mm
        self.progress("reference", (frame, metrics, status))
        return frame, metrics, status

    def run(self, plan: ScanPlan, stop_event: threading.Event | None = None) -> list[PointResult]:
        plan.validate()
        if self.background is None or self.reference_metrics is None:
            raise RuntimeError("Capture background and reference before scanning.")
        if self.reference_metrics.oa <= 0:
            raise RuntimeError("The reference OA integral must be positive.")
        results: list[PointResult] = []
        for index, target in enumerate(plan.positions()):
            self._check_stop(stop_event)
            target_mm = float(target)
            self.progress("moving", (index + 1, plan.points, target_mm))
            if hasattr(self.camera, "set_z"):
                self.camera.set_z(target_mm)
            try:
                status = self.stage.move_to(
                    target_mm, timeout_seconds=plan.move_timeout_seconds,
                    tolerance_mm=plan.tolerance_mm, cancel_event=stop_event
                )
            except InterruptedError as exc:
                raise ScanStopped("Movement stopped by the operator.") from exc
            self._settle(plan.settle_seconds, stop_event)
            point_metrics: list[Metrics] = []
            for frame_index in range(plan.frames_per_point):
                self._check_stop(stop_event)
                frame = self.camera.capture(timeout_seconds=10.0)
                self._check_stop(stop_event)
                metrics = analyze(frame.pixels, self.background, self.roi,
                                  frame.settings.bit_depth)
                normalized = normalize(metrics, self.reference_metrics)
                self.store.append_frame(
                    frame.pixels, point_index=index, frame_index=frame_index,
                    z_commanded=target_mm, z_actual=status.position_mm,
                    metrics=metrics, normalized=normalized,
                    captured_at=frame.captured_at,
                )
                point_metrics.append(metrics)
                self.progress("frame", (index + 1, plan.points, frame, metrics,
                                        normalized, status))
                # Saturation is a recorded diagnostic and visual warning only.
                # Never raise here: continue acquisition and preserve every frame.
            aggregate, oa_std, ca_std = aggregate_metrics(point_metrics)
            normalized = normalize(aggregate, self.reference_metrics)
            self.store.append_point(
                point_index=index, z_commanded=target_mm,
                z_actual=status.position_mm, metrics=aggregate,
                normalized=normalized, frame_count=len(point_metrics),
                oa_std=oa_std, ca_std=ca_std,
            )
            point = PointResult(index, target_mm, status.position_mm,
                                aggregate, normalized, oa_std, ca_std,
                                len(point_metrics))
            results.append(point)
            self.progress("point", point)
        return results
