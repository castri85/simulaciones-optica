"""Intensity measurements from one raw camera image per Z position.

The open signal uses the entire sensor.  The closed signal uses a fixed
rectangular region of that same image, following Igor's original script.
These are camera-count ratios, not absolute optical transmittances.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

import numpy as np


@dataclass(frozen=True)
class Roi:
    """A fixed, zero-based rectangle in the raw image."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        values = (self.x, self.y, self.width, self.height)
        if any(not isinstance(value, (int, np.integer)) for value in values):
            raise TypeError("ROI coordinates and dimensions must be integers")
        if self.x < 0 or self.y < 0 or self.width <= 0 or self.height <= 0:
            raise ValueError("ROI must have nonnegative coordinates and positive dimensions")

    def slices_for(self, shape: tuple[int, int]) -> tuple[slice, slice]:
        height, width = shape
        if self.x + self.width > width or self.y + self.height > height:
            raise ValueError("Closed-aperture ROI extends beyond the image")
        return (slice(self.y, self.y + self.height), slice(self.x, self.x + self.width))


@dataclass(frozen=True)
class CircleRoi:
    """Fixed circular CA aperture in sensor pixel coordinates."""
    x: float
    y: float
    radius: float

    def slices_for(self, shape):
        if not all(np.isfinite(v) for v in (self.x, self.y, self.radius)) or self.radius <= 0:
            raise ValueError("El centro y el radio deben ser finitos; el radio debe ser positivo.")
        if self.x - self.radius < 0 or self.y - self.radius < 0 or self.x + self.radius > shape[1] - 1 or self.y + self.radius > shape[0] - 1:
            raise ValueError("El ROI circular sale del sensor.")
        return (slice(int(np.floor(self.y-self.radius)), int(np.ceil(self.y+self.radius))+1),
                slice(int(np.floor(self.x-self.radius)), int(np.ceil(self.x+self.radius))+1))

    def mask_for(self, slices):
        yy, xx = np.ogrid[slices[0].start:slices[0].stop, slices[1].start:slices[1].stop]
        return (xx-self.x)**2 + (yy-self.y)**2 <= self.radius**2


@dataclass(frozen=True)
class TrackingCircleRoi(CircleRoi):
    """Automatic radius: recompute the maximum-integral disk for each frame."""
    tracking: bool = True


def maximum_integral_circle(frame, background, radius):
    """Find the full integer-centered disk with greatest signed corrected sum.

    Its positive-weighted centroid is returned separately; the disk is not
    shifted away from its maximum-integral center. Ties use row, then column.
    """
    if isinstance(radius, bool) or int(radius) != radius or radius < 1:
        raise ValueError("El radio automático debe ser un entero positivo en píxeles.")
    image = _image_array(frame, "frame").astype(np.float64) - _image_array(background, "background")
    if image.shape != np.asarray(background).shape:
        raise ValueError("Background dimensions must match the raw frame")
    r = int(radius)
    if min(image.shape) < 2*r+1:
        raise ValueError("El círculo automático no cabe completo en el sensor.")
    yy, xx = np.ogrid[-r:r+1, -r:r+1]
    mask = (xx*xx + yy*yy <= r*r)
    try:
        from scipy.signal import fftconvolve
        scores = fftconvolve(image, mask.astype(float), mode="valid")
    except ImportError:
        shape = (image.shape[0] + 2*r, image.shape[1] + 2*r)
        scores = np.fft.irfftn(np.fft.rfftn(image, shape) * np.fft.rfftn(mask.astype(float), shape), shape)
        scores = scores[2*r:image.shape[0], 2*r:image.shape[1]]
    iy, ix = np.unravel_index(np.argmax(np.round(scores, 7)), scores.shape)
    x, y = int(ix+r), int(iy+r)
    positive = np.maximum(image[y-r:y+r+1, x-r:x+r+1], 0) * mask
    total = float(positive.sum())
    centroid = ((x + float((positive * xx).sum()) / total,
                 y + float((positive * yy).sum()) / total) if total > 0 else (float("nan"), float("nan")))
    return CircleRoi(x, y, r), centroid


@dataclass(frozen=True)
class Metrics:
    """Raw-background camera-count signals and image diagnostics."""

    oa: float
    ca: float
    saturated_pixels: int
    saturation_fraction: float
    raw_peak: float
    corrected_peak: float
    peak_x: int
    peak_y: int
    centroid_x: float
    centroid_y: float


@dataclass(frozen=True)
class Normalized:
    """Both image integrals divided by OA from one illuminated reference.

    ``t_ca`` retains the CSV field name but is CA/OA_ref, not CA/CA_ref.
    The ratio of the two fields is CA/OA for the measured image.
    """

    t_oa: float
    t_ca: float
    ratio: float


NORMALIZATION_POLICY = "oa_reference_for_oa_and_ca_v1"


@dataclass(frozen=True)
class Saturation:
    """Clipped RAW sensor pixels, independent of ROI/background/display scaling."""

    saturated_pixels: int
    total_pixels: int
    level: int
    raw_peak: float

    @property
    def fraction(self) -> float:
        return self.saturated_pixels / self.total_pixels

    @property
    def detected(self) -> bool:
        # Even one clipped beam pixel matters; do not round before testing.
        return self.saturated_pixels > 0


def _image_array(image: np.ndarray, name: str) -> np.ndarray:
    array = np.asarray(image)
    is_real = np.issubdtype(array.dtype, np.integer) or np.issubdtype(array.dtype, np.floating)
    if array.ndim != 2 or not is_real:
        raise ValueError(f"{name} must be a two-dimensional numeric array")
    if array.size == 0 or not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must be nonempty and finite")
    return array


def make_background(frames: Iterable[np.ndarray]) -> np.ndarray:
    """Return the pixelwise median of dark frames as float64.

    The caller chooses the number of frames; the acquisition UI defaults to 20.
    """

    arrays: list[np.ndarray] = []
    expected_shape: tuple[int, int] | None = None
    for frame in frames:
        array = _image_array(frame, "dark frame")
        if expected_shape is None:
            expected_shape = array.shape
        elif array.shape != expected_shape:
            raise ValueError("All dark frames must have the same dimensions")
        arrays.append(array)
    if not arrays:
        raise ValueError("At least one dark frame is required")
    return np.median(np.stack(arrays, axis=0), axis=0).astype(np.float64)


def raw_saturation(frame: np.ndarray, bit_depth: int) -> Saturation:
    """Use the camera's ADC depth, not uint16 storage or an 8-bit preview.

    A 10-bit CS165CU clips at 1023 even though its SDK buffer is uint16.
    Inspect the full sensor before dark subtraction: correction cannot recover
    information lost by clipping. The input array is never modified.
    """
    raw = _image_array(frame, "frame")
    if not isinstance(bit_depth, (int, np.integer)) or not 1 <= bit_depth <= 32:
        raise ValueError("bit_depth must be an integer between 1 and 32")
    level = (1 << int(bit_depth)) - 1
    return Saturation(int(np.count_nonzero(raw >= level)), raw.size,
                      level, float(np.max(raw)))


def analyze(
    frame: np.ndarray,
    background: np.ndarray,
    roi: Roi,
    bit_depth: int,
) -> Metrics:
    """Analyze one raw frame using a fixed camera-space closed ROI.

    Background subtraction is signed; negative corrected values contribute to
    the OA/CA sums.  The centroid alone uses positive corrected counts as
    weights because a negative photon weight has no spatial interpretation.
    """

    raw = _image_array(frame, "frame")
    dark = _image_array(background, "background")
    if raw.shape != dark.shape:
        raise ValueError("Background dimensions must match the raw frame")
    saturation = raw_saturation(raw, bit_depth)
    ca_slices = roi.slices_for(raw.shape)
    corrected = np.subtract(raw, dark, dtype=np.float64)
    peak_y, peak_x = (int(i) for i in np.unravel_index(np.argmax(corrected), raw.shape))
    # Capture signed photometry before reusing this private buffer for centroid weights.
    oa = float(np.sum(corrected, dtype=np.float64))
    ca_crop = corrected[ca_slices]
    ca = float(np.sum(ca_crop[roi.mask_for(ca_slices)] if hasattr(roi, "mask_for") else ca_crop, dtype=np.float64))
    corrected_peak = float(corrected[peak_y, peak_x])
    positive = np.maximum(corrected, 0.0, out=corrected)
    positive_sum = float(np.sum(positive, dtype=np.float64))
    if positive_sum > 0.0:
        y_axis = np.arange(raw.shape[0], dtype=np.float64)
        x_axis = np.arange(raw.shape[1], dtype=np.float64)
        centroid_y = float(np.dot(y_axis, positive.sum(axis=1)) / positive_sum)
        centroid_x = float(np.dot(x_axis, positive.sum(axis=0)) / positive_sum)
    else:
        centroid_x = float("nan")
        centroid_y = float("nan")

    return Metrics(
        oa=oa,
        ca=ca,
        saturated_pixels=saturation.saturated_pixels,
        saturation_fraction=saturation.fraction,
        raw_peak=saturation.raw_peak,
        corrected_peak=corrected_peak,
        peak_x=peak_x,
        peak_y=peak_y,
        centroid_x=centroid_x,
        centroid_y=centroid_y,
    )


def normalize(metrics: Metrics, reference_metrics: Metrics) -> Normalized:
    """Scale both OA and CA by the OA integral of the saved reference image.

    A nonpositive OA reference is invalid. If measured OA is zero, CA/OA is
    undefined while the two individually scaled signals remain available.
    """

    if not np.isfinite(reference_metrics.oa) or reference_metrics.oa <= 0:
        raise ValueError("Open-aperture reference signal must be positive")
    t_oa = float(metrics.oa / reference_metrics.oa)
    t_ca = float(metrics.ca / reference_metrics.oa)
    ratio = float(t_ca / t_oa) if t_oa != 0.0 else float("nan")
    return Normalized(t_oa=t_oa, t_ca=t_ca, ratio=ratio)


def aggregate_metrics(metrics: list[Metrics]) -> tuple[Metrics, float, float]:
    """Exactly the online per-Z reduction, shared with image post-analysis.

    Integrals and finite centroids are averaged. Saturation is the worst frame,
    and peak coordinates belong to the strongest corrected peak, not the last
    image or an averaged image. SD is sample SD; one frame has SD zero.
    """
    if not metrics:
        raise ValueError("At least one frame is required per Z position")
    oa = np.array([m.oa for m in metrics], dtype=float)
    ca = np.array([m.ca for m in metrics], dtype=float)
    peak = max(metrics, key=lambda item: item.corrected_peak)
    x = [m.centroid_x for m in metrics if np.isfinite(m.centroid_x)]
    y = [m.centroid_y for m in metrics if np.isfinite(m.centroid_y)]
    combined = replace(
        metrics[-1], oa=float(np.mean(oa)), ca=float(np.mean(ca)),
        saturated_pixels=max(m.saturated_pixels for m in metrics),
        saturation_fraction=max(m.saturation_fraction for m in metrics),
        raw_peak=max(m.raw_peak for m in metrics),
        corrected_peak=peak.corrected_peak, peak_x=peak.peak_x, peak_y=peak.peak_y,
        centroid_x=float(np.mean(x)) if x else float("nan"),
        centroid_y=float(np.mean(y)) if y else float("nan"),
    )
    return (combined, float(np.std(oa, ddof=1)) if len(oa) > 1 else 0.0,
            float(np.std(ca, ddof=1)) if len(ca) > 1 else 0.0)
