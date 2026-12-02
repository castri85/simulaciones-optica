"""Incremental, self-contained storage for one Z-scan session."""

from __future__ import annotations

import csv
import json
import math
import os
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

import numpy as np
from PIL import Image

from .analysis import Metrics, Normalized


_METRIC_COLUMNS = (
    "oa",
    "ca",
    "t_oa",
    "t_ca",
    "ratio",
    "saturated_pixels",
    "saturation_fraction",
    "raw_peak",
    "corrected_peak",
    "peak_x",
    "peak_y",
    "centroid_x",
    "centroid_y",
)
_FRAME_COLUMNS = (
    "captured_at",
    "point_index",
    "frame_index",
    "z_commanded_mm",
    "z_actual_mm",
    *_METRIC_COLUMNS,
    "image_path",
    "png_path",
)
_POINT_COLUMNS = (
    "point_index",
    "z_commanded_mm",
    "z_actual_mm",
    "frame_count",
    *_METRIC_COLUMNS,
    "oa_std",
    "ca_std",
    "oa_sem",
    "ca_sem",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_value(value: Any) -> Any:
    if is_dataclass(value):
        return _json_value(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, (datetime, Path)):
        return value.isoformat() if isinstance(value, datetime) else str(value)
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Cannot store metadata value of type {type(value).__name__}")


def _image(image: np.ndarray, name: str) -> np.ndarray:
    array = np.asarray(image)
    is_real = np.issubdtype(array.dtype, np.integer) or np.issubdtype(array.dtype, np.floating)
    if array.ndim != 2 or not is_real:
        raise ValueError(f"{name} must be a two-dimensional numeric array")
    if array.size == 0 or not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must be nonempty and finite")
    return array


def _png_pixels(image: np.ndarray, name: str, *, round_values: bool = False) -> np.ndarray:
    """Convert monochrome camera values to lossless 16-bit PNG pixels.

    Camera frames retain their exact unsigned sensor values. The dark
    background is a floating-point median, so that image is rounded to the
    nearest sensor value only for its optional PNG copy; its NPY remains exact.
    """
    array = _image(image, name)
    if np.issubdtype(array.dtype, np.floating):
        rounded = np.rint(array)
        if not round_values and not np.array_equal(array, rounded):
            raise ValueError(f"{name} contains fractional values that cannot be represented in PNG")
        array = rounded
    if np.any(array < 0) or np.any(array > np.iinfo(np.uint16).max):
        raise ValueError(f"{name} must fit the unsigned 16-bit PNG range")
    return np.ascontiguousarray(array, dtype=np.uint16)


def _number(value: float, name: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _time(value: datetime | str | None) -> str:
    if value is None:
        return _now()
    return value.isoformat() if isinstance(value, datetime) else str(value)


def _metric_values(metrics: Metrics, normalized: Normalized | None) -> dict[str, Any]:
    return {
        **asdict(metrics),
        "t_oa": normalized.t_oa if normalized else "",
        "t_ca": normalized.t_ca if normalized else "",
        "ratio": normalized.ratio if normalized else "",
    }


class SessionStore:
    """Create a unique session before acquisition and persist every step.

    All paths are relative to ``session_dir`` inside the manifest/CSVs.  A
    new session never adopts an existing directory, and capture files use
    exclusive creation so repeat point/frame indices cannot overwrite data.
    """

    def __init__(self, output_root: str | Path, metadata: Mapping[str, Any], *,
                 save_png: bool = False):
        if not isinstance(metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        if not isinstance(save_png, bool):
            raise TypeError("save_png must be a bool")
        root = Path(output_root).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        for _ in range(10):
            name = f"zscan_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}"
            candidate = root / name
            try:
                candidate.mkdir(exist_ok=False)
            except FileExistsError:
                continue
            self.session_dir = candidate
            break
        else:
            raise FileExistsError("Could not create a unique Z-scan session")
        (self.session_dir / "raw").mkdir()
        self.save_png = save_png
        if self.save_png:
            (self.session_dir / "png").mkdir()
        self._manifest_path = self.session_dir / "manifest.json"
        self._frames_csv = self.session_dir / "frames.csv"
        self._points_csv = self.session_dir / "points.csv"
        self._background_saved = False
        self._reference_saved = False
        self._closed = False
        self._point_indices: set[int] = set()
        self.manifest: dict[str, Any] = {
            "schema_version": 1,
            "created_at": _now(),
            "status": "created",
            "metadata": _json_value(metadata),
            "image_exports": {
                "npy": True,
                "png": self.save_png,
                "png_encoding": "16-bit grayscale; sensor values retained",
                "background_png_conversion": "rounded to nearest uint16 sensor value",
            },
            "background": None,
            "reference": None,
            "frame_count": 0,
            "point_count": 0,
        }
        self._write_manifest()
        self._init_csv(self._frames_csv, _FRAME_COLUMNS)
        self._init_csv(self._points_csv, _POINT_COLUMNS)

    def update_metadata(self, **changes: Any) -> None:
        """Persist newly known session settings without replacing earlier facts."""

        self._ensure_open()
        existing = self.manifest["metadata"]
        duplicates = set(changes).intersection(existing)
        if duplicates:
            raise ValueError(f"Metadata keys already exist: {', '.join(sorted(duplicates))}")
        converted = _json_value(changes)
        existing.update(converted)
        self._write_manifest()

    @property
    def closed(self) -> bool:
        """Whether the manifest has already been finalized."""
        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("This session has already been finalized")

    def _write_manifest(self) -> None:
        temp = self.session_dir / f".manifest_{uuid4().hex}.tmp"
        try:
            with temp.open("x", encoding="utf-8") as handle:
                json.dump(self.manifest, handle, indent=2, ensure_ascii=False, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self._manifest_path)
        finally:
            if temp.exists():
                temp.unlink()

    @staticmethod
    def _init_csv(path: Path, fields: tuple[str, ...]) -> None:
        with path.open("x", encoding="utf-8", newline="") as handle:
            csv.DictWriter(handle, fieldnames=fields).writeheader()
            handle.flush()
            os.fsync(handle.fileno())

    @staticmethod
    def _append_csv(path: Path, fields: tuple[str, ...], row: dict[str, Any]) -> None:
        with path.open("a", encoding="utf-8", newline="") as handle:
            csv.DictWriter(handle, fieldnames=fields).writerow(row)
            handle.flush()
            os.fsync(handle.fileno())

    @staticmethod
    def _save_array(path: Path, image: np.ndarray) -> None:
        with path.open("xb") as handle:
            np.save(handle, image, allow_pickle=False)
            handle.flush()
            os.fsync(handle.fileno())

    @staticmethod
    def _save_png(path: Path, image: np.ndarray, *, round_values: bool = False) -> None:
        """Write a grayscale PNG without changing raw uint16 frame values."""
        pixels = _png_pixels(image, path.stem, round_values=round_values)
        with path.open("xb") as handle:
            Image.fromarray(pixels).save(handle, format="PNG")
            handle.flush()
            os.fsync(handle.fileno())

    @staticmethod
    def _save_json(path: Path, data: Mapping[str, Any]) -> None:
        with path.open("x", encoding="utf-8") as handle:
            json.dump(_json_value(data), handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())

    def save_background(
        self,
        background: np.ndarray,
        *,
        frame_count: int = 20,
        settings: Any = None,
        captured_at: datetime | str | None = None,
    ) -> Path:
        self._ensure_open()
        if self._background_saved:
            raise RuntimeError("Background has already been saved")
        if frame_count < 1:
            raise ValueError("frame_count must be positive")
        array = _image(background, "background").astype(np.float64)
        path = self.session_dir / "background.npy"
        self._save_array(path, array)
        png_path = ""
        if self.save_png:
            png_relative = Path("png") / "background.png"
            self._save_png(self.session_dir / png_relative, array, round_values=True)
            png_path = png_relative.as_posix()
        info = {
            "image_path": path.name,
            "png_path": png_path,
            "captured_at": _time(captured_at),
            "frame_count": int(frame_count),
            "shape": list(array.shape),
            "dtype": str(array.dtype),
            "settings": _json_value(settings),
        }
        self._save_json(self.session_dir / "background.json", info)
        self._background_saved = True
        self.manifest["background"] = info
        self.manifest["status"] = "background_saved"
        self._write_manifest()
        return path

    def save_reference(
        self,
        frame: np.ndarray,
        *,
        z_commanded: float,
        z_actual: float,
        metrics: Metrics,
        settings: Any = None,
        captured_at: datetime | str | None = None,
        capture_mode: str = "move_to_z",
    ) -> Path:
        self._ensure_open()
        if not self._background_saved:
            raise RuntimeError("Save the background before the reference")
        if self._reference_saved:
            raise RuntimeError("Reference has already been saved")
        array = _image(frame, "reference frame")
        info = {
            "image_path": "reference.npy",
            "png_path": "png/reference.png" if self.save_png else "",
            "capture_mode": capture_mode,
            "captured_at": _time(captured_at),
            "z_commanded_mm": _number(z_commanded, "z_commanded"),
            "z_actual_mm": _number(z_actual, "z_actual"),
            "shape": list(array.shape),
            "dtype": str(array.dtype),
            "settings": _json_value(settings),
            "metrics": _json_value(metrics),
        }
        path = self.session_dir / "reference.npy"
        self._save_array(path, array)
        if self.save_png:
            self._save_png(self.session_dir / info["png_path"], array)
        self._save_json(self.session_dir / "reference.json", info)
        self._reference_saved = True
        self.manifest["reference"] = info
        self.manifest["status"] = "ready"
        self._write_manifest()
        return path

    def append_frame(
        self,
        frame: np.ndarray,
        *,
        point_index: int,
        frame_index: int,
        z_commanded: float,
        z_actual: float,
        metrics: Metrics,
        normalized: Normalized | None = None,
        captured_at: datetime | str | None = None,
    ) -> Path:
        self._ensure_open()
        if not self._reference_saved:
            raise RuntimeError("Save the illuminated reference before scan frames")
        if point_index < 0 or frame_index < 0:
            raise ValueError("point_index and frame_index must be nonnegative")
        array = _image(frame, "scan frame")
        relative = Path("raw") / f"point_{point_index:04d}_frame_{frame_index:04d}.npy"
        png_relative = Path("png") / relative.with_suffix(".png").name if self.save_png else None
        path = self.session_dir / relative
        row = {
            "captured_at": _time(captured_at),
            "point_index": point_index,
            "frame_index": frame_index,
            "z_commanded_mm": _number(z_commanded, "z_commanded"),
            "z_actual_mm": _number(z_actual, "z_actual"),
            **_metric_values(metrics, normalized),
            "image_path": relative.as_posix(),
            "png_path": png_relative.as_posix() if png_relative else "",
        }
        self._save_array(path, array)
        if png_relative is not None:
            self._save_png(self.session_dir / png_relative, array)
        self._append_csv(self._frames_csv, _FRAME_COLUMNS, row)
        self.manifest["frame_count"] += 1
        self.manifest["status"] = "running"
        self._write_manifest()
        return path

    def append_point(
        self,
        *,
        point_index: int,
        z_commanded: float,
        z_actual: float,
        metrics: Metrics,
        normalized: Normalized | None,
        frame_count: int,
        oa_std: float = 0.0,
        ca_std: float = 0.0,
    ) -> None:
        self._ensure_open()
        if not self._reference_saved:
            raise RuntimeError("Save the illuminated reference before scan points")
        if point_index < 0 or point_index in self._point_indices:
            raise ValueError("point_index must be nonnegative and unique")
        if frame_count < 1:
            raise ValueError("frame_count must be positive")
        oa_std = _number(oa_std, "oa_std")
        ca_std = _number(ca_std, "ca_std")
        if oa_std < 0 or ca_std < 0:
            raise ValueError("Signal standard deviations cannot be negative")
        row = {
            "point_index": point_index,
            "z_commanded_mm": _number(z_commanded, "z_commanded"),
            "z_actual_mm": _number(z_actual, "z_actual"),
            "frame_count": frame_count,
            **_metric_values(metrics, normalized),
            "oa_std": oa_std,
            "ca_std": ca_std,
            "oa_sem": oa_std / math.sqrt(frame_count),
            "ca_sem": ca_std / math.sqrt(frame_count),
        }
        self._append_csv(self._points_csv, _POINT_COLUMNS, row)
        self._point_indices.add(point_index)
        self.manifest["point_count"] += 1
        self.manifest["status"] = "running"
        self._write_manifest()

    def finalize(self, status: str, error: str | None = None) -> None:
        self._ensure_open()
        allowed = {
            "complete", "stopped", "emergency", "error", "closed",
            "disconnected", "camera_changed", "superseded",
            "background_replaced", "reference_replaced", "roi_changed", "home_changed",
        }
        if status not in allowed:
            raise ValueError(f"Unknown final session status: {status!r}")
        self.manifest["status"] = status
        self.manifest["ended_at"] = _now()
        if error is not None:
            self.manifest["error"] = str(error)
        self._write_manifest()
        self._closed = True
