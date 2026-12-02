"""Offline image reanalysis for Igor's Z-scan; never imports a hardware driver.

NPY is authoritative, including fractional dark medians. Images are streamed,
not stacked: the acquisition PC uses a 32-bit interpreter. Online and offline
photometry share analysis.py, including the per-position reduction.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from .analysis import (NORMALIZATION_POLICY, Metrics, Roi, TrackingCircleRoi,
                       aggregate_metrics, analyze, normalize, maximum_integral_circle)
from .version import APP_VERSION


def read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def number(value) -> float:
    return float(value) if value not in (None, "") else float("nan")


def discover_sessions(project: Path) -> list[dict]:
    """List all sessions; selection defaults to the newest complete image scan."""
    sessions = []
    for path in sorted((Path(project) / "measurements").rglob("manifest.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        sessions.append(dict(directory=str(path.parent), name=path.parent.name,
                             status=doc.get("status"), frames=doc.get("frame_count", 0),
                             points=doc.get("point_count", 0), created_at=doc.get("created_at", "")))
    return sorted(sessions, key=lambda s: (s["created_at"], s["name"]))


def select_session(project: Path, selected: str | Path | None = None) -> Path:
    if selected is not None:
        path = Path(str(selected).strip().strip('\"').strip("'")).expanduser()
        candidates = ([path] if path.is_absolute() else
                      [Path(project) / path, Path(project) / "measurements" / path])
        for candidate in candidates:
            candidate = candidate.resolve()
            if candidate.name.lower() == "manifest.json":
                candidate = candidate.parent
            if (candidate / "manifest.json").is_file():
                return candidate
        if not path.is_absolute() and len(path.parts) == 1:
            matches = [Path(s["directory"]) for s in discover_sessions(project)
                       if s["name"] == path.name]
            if len(matches) == 1:
                return matches[0].resolve()
            if len(matches) > 1:
                raise ValueError(f"Ambiguous session name {path.name!r}; use a full path.")
        raise FileNotFoundError(
            f"No session manifest.json found for {selected!s}. Use a session name "
            "under measurements, a full folder path, or its manifest.json path."
        )
    candidates = [s for s in discover_sessions(project)
                  if s["status"] == "complete" and s["frames"] and s["points"]]
    if not candidates:
        raise FileNotFoundError("No complete image scan found. Set SESSION_DIR to a partial session.")
    return Path(max(candidates, key=lambda s: (s["created_at"], s["name"]))["directory"]).resolve()


def session_path(session: Path, relative: str) -> Path:
    """Use portable, session-relative paths, without escaping into another run."""
    path = (session / str(relative).replace("\\", "/")).resolve()
    if not path.is_relative_to(session.resolve()):
        raise ValueError(f"Image path is outside the selected session: {relative}")
    return path


def load_raw(path: Path) -> np.ndarray:
    if path.suffix.lower() == ".npy":
        return np.load(path, allow_pickle=False)
    with Image.open(path) as image:
        pixels = np.array(image)
    if pixels.ndim != 2 or not np.issubdtype(pixels.dtype, np.integer):
        raise ValueError("PNG fallback requires an original grayscale sensor-value export")
    return pixels


def circle_signal(raw: np.ndarray, background: np.ndarray, metrics: Metrics,
                  radius: float) -> dict:
    """Signed counts in a moving circle about the FULL-FRAME Igor centroid.

    Unlike SPR's ROI centroid, Igor uses all positive corrected sensor pixels
    to locate the centroid. Only the small circle crop is allocated here.
    """
    x, y = metrics.centroid_x, metrics.centroid_y
    if not (math.isfinite(x) and math.isfinite(y)):
        return dict(circle_sum=float("nan"), circle_pixel_count=0, circle_clipped=False)
    height, width = raw.shape
    x0, x1 = max(0, math.ceil(x - radius)), min(width, math.floor(x + radius) + 1)
    y0, y1 = max(0, math.ceil(y - radius)), min(height, math.floor(y + radius) + 1)
    yy, xx = np.ogrid[y0:y1, x0:x1]
    mask = (xx - x) ** 2 + (yy - y) ** 2 <= radius ** 2
    corrected = raw[y0:y1, x0:x1].astype(float) - background[y0:y1, x0:x1]
    return dict(circle_sum=float(corrected[mask].sum(dtype=np.float64)),
                circle_pixel_count=int(mask.sum()),
                circle_clipped=bool(x-radius < 0 or y-radius < 0 or
                                    x+radius > width-1 or y+radius > height-1))


def _normalized(metrics: Metrics, reference: Metrics) -> dict:
    if reference.oa <= 0:
        return dict(t_oa=float("nan"), t_ca=float("nan"), ratio=float("nan"))
    return asdict(normalize(metrics, reference))


def _finite_mean(values) -> float:
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    return float(values.mean()) if values.size else float("nan")


@dataclass
class ImageAnalysis:
    session: Path
    manifest: dict
    roi: Roi
    recorded_roi: Roi
    bit_depth: int
    circle_radius: float
    background: np.ndarray
    reference: np.ndarray
    reference_metrics: Metrics
    reference_circle: dict
    frames: list[dict]
    points: list[dict]
    saved_points: list[dict]
    comparison: list[dict]
    issues: list[str]
    skipped_frames: list[dict]
    source_stats: list[dict]


def comparison_rows(recomputed: list[dict], recorded: list[dict], keys: tuple,
                    fields: list[str], scope: str) -> list[dict]:
    originals = {tuple(int(r[k]) for k in keys): r for r in recorded}
    rows = []
    for field in fields:
        pairs = [(number(row.get(field)), number(originals[key].get(field)))
                 for row in recomputed
                 if (key := tuple(int(row[k]) for k in keys)) in originals]
        if not pairs:
            continue
        a, b = np.asarray(pairs, dtype=float).T
        finite = np.isfinite(a) & np.isfinite(b)
        rows.append(dict(scope=scope, field=field, compared=len(pairs),
                         mismatches=int(np.count_nonzero(~np.isclose(a, b, rtol=1e-9,
                                                                     atol=1e-9, equal_nan=True))),
                         max_abs_difference=float(np.max(np.abs(a[finite]-b[finite])))
                         if finite.any() else float("nan")))
    return rows


def analyze_session(session: str | Path, *, roi_override: Roi | None = None,
                    circle_radius: float = 50, allow_png_fallback: bool = False,
                    skip_missing_images: bool = False, progress=None,
                    compare_fixed_circle: bool = False) -> ImageAnalysis:
    session = Path(session).resolve()
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    meta = manifest["metadata"]
    recorded_roi = Roi(**meta["closed_roi"])
    roi = roi_override or recorded_roi
    if not math.isfinite(circle_radius) or circle_radius <= 0:
        raise ValueError("Circle radius must be positive and finite")
    settings = meta.get("camera") or manifest["reference"]["settings"]
    bits = int(settings["bit_depth"])
    for label in ("background", "reference"):
        recorded = manifest[label]
        if recorded is None:
            raise ValueError(f"Session has no saved {label}")
        calibration = recorded.get("settings") or {}
        for key in ("serial", "width", "height", "bit_depth", "exposure_ms", "gain_db"):
            if key in calibration and key in settings and calibration[key] != settings[key]:
                raise ValueError(f"Incompatible {label} camera setting: {key}")
    background_path = session_path(session, manifest["background"]["image_path"])
    if background_path.suffix.lower() != ".npy":
        raise ValueError("Exact reanalysis requires the original floating-point background NPY")
    background = load_raw(background_path)
    reference_path = session_path(session, manifest["reference"]["image_path"])
    reference = load_raw(reference_path)
    if reference.shape != (int(settings["height"]), int(settings["width"])):
        raise ValueError("Reference dimensions do not match the recorded camera")
    tracking = bool(getattr(roi, "tracking", False))
    if tracking:
        reference_circle, ref_local_centroid = maximum_integral_circle(reference, background, roi.radius)
        roi = TrackingCircleRoi(reference_circle.x, reference_circle.y, reference_circle.radius)
    fixed_slices = roi.slices_for(reference.shape) if tracking and compare_fixed_circle else None
    fixed_mask = roi.mask_for(fixed_slices) if fixed_slices is not None else None
    ref_metrics = analyze(reference, background, roi, bits)
    ref_circle = circle_signal(reference, background, ref_metrics, circle_radius)
    issues = []
    if ref_metrics.oa <= 0:
        issues.append("Nonpositive reference OA integral: scaled curves are undefined (NaN).")
    recorded_policy = meta.get("normalization_policy")
    if recorded_policy != NORMALIZATION_POLICY:
        issues.append(
            "The session predates or lacks the OA-reference normalization policy: "
            "CA/OA_ref and CA/OA are recomputed, but recorded t_ca/ratio columns "
            "are not compared with this version. Original files are unchanged."
        )
    if ref_metrics.saturated_pixels:
        issues.append("The RAW reference is saturated. Values are retained and flagged.")
    if roi != recorded_roi:
        issues.append("Exploratory ROI: online CA comparisons are intentionally disabled.")
    original_frames = read_csv(session / "frames.csv")
    saved_points = read_csv(session / "points.csv")
    saved_by_index = {int(row["point_index"]): row for row in saved_points}
    rows, skipped, stats = [], [], []
    origin = None
    seen = set()
    if progress:
        progress(0, len(original_frames))
    for index, row in enumerate(original_frames):
        key = (int(row["point_index"]), int(row["frame_index"]))
        if key in seen:
            raise ValueError(f"Duplicate point/frame indices: {key}")
        seen.add(key)
        path = session_path(session, row["image_path"])
        used_png = False
        if not path.is_file() and allow_png_fallback and row.get("png_path"):
            path = session_path(session, row["png_path"])
            used_png = True
        if not path.is_file():
            if not skip_missing_images:
                raise FileNotFoundError(f"Missing raw image: {path}")
            skipped.append(dict(row, reason="missing raw image"))
            continue
        raw = load_raw(path)
        if tracking:
            frame_roi, local_centroid = maximum_integral_circle(raw, background, roi.radius)
        else:
            frame_roi, local_centroid = roi, (float("nan"), float("nan"))
        metrics = analyze(raw, background, frame_roi, bits)
        circle = circle_signal(raw, background, metrics, circle_radius)
        timestamp = datetime.fromisoformat(row["captured_at"].replace("Z", "+00:00"))
        if origin is None:
            origin = timestamp
        # Measured wall-clock intervals include motor travel and settling.
        elapsed = (timestamp - origin).total_seconds()
        result = dict(point_index=key[0], frame_index=key[1], captured_at=row["captured_at"],
                      elapsed_seconds=elapsed, z_commanded_mm=number(row["z_commanded_mm"]),
                      z_actual_mm=number(row["z_actual_mm"]), **asdict(metrics),
                      **_normalized(metrics, ref_metrics), **circle,
                      used_png=used_png, source_path=str(path.relative_to(session)))
        if tracking:
            result.update(ca_roi_x=frame_roi.x, ca_roi_y=frame_roi.y,
                          ca_centroid_x=local_centroid[0], ca_centroid_y=local_centroid[1])
            if fixed_mask is not None:
                corrected_fixed = np.subtract(raw[fixed_slices], background[fixed_slices], dtype=np.float64)
                result["ca_fixed"] = float(corrected_fixed[fixed_mask].sum(dtype=np.float64))
        result["circle_t"] = (circle["circle_sum"] / ref_circle["circle_sum"]
                              if ref_circle["circle_sum"] > 0 else float("nan"))
        rows.append(result)
        stat = path.stat()
        stats.append(dict(path=result["source_path"], size=stat.st_size, mtime_ns=stat.st_mtime_ns))
        if progress and (index == 0 or (index+1) % 25 == 0 or index+1 == len(original_frames)):
            progress(index+1, len(original_frames))
        del raw  # The next frame never accumulates a full image stack.
    expected = int(meta.get("scan_plan", {}).get("frames_per_point", 0))
    points = []
    grouped = {}
    for row in rows:
        grouped.setdefault(row["point_index"], []).append(row)
    metric_keys = Metrics.__dataclass_fields__
    for point_index, group in sorted(grouped.items()):
        metrics, oa_std, ca_std = aggregate_metrics(
            [Metrics(**{k: row[k] for k in metric_keys}) for row in group])
        count = len(group)
        recorded = saved_by_index.get(point_index)
        complete = recorded is not None and count == int(recorded["frame_count"])
        point = dict(point_index=point_index, z_commanded_mm=group[0]["z_commanded_mm"],
                     z_actual_mm=group[0]["z_actual_mm"], frame_count=count,
                     point_complete=complete, expected_frames=expected or None,
                     elapsed_seconds=_finite_mean([r["elapsed_seconds"] for r in group]),
                     **asdict(metrics), **_normalized(metrics, ref_metrics),
                     oa_std=oa_std, ca_std=ca_std,
                     oa_sem=oa_std/math.sqrt(count), ca_sem=ca_std/math.sqrt(count),
                     circle_sum=_finite_mean([r["circle_sum"] for r in group]),
                     circle_t=_finite_mean([r["circle_t"] for r in group]),
                     circle_clipped=any(r["circle_clipped"] for r in group))
        if tracking:
            for field in ("ca_roi_x", "ca_roi_y", "ca_centroid_x", "ca_centroid_y"):
                point[field] = _finite_mean([r[field] for r in group])
            if fixed_mask is not None:
                point["ca_fixed"] = _finite_mean([r["ca_fixed"] for r in group])
        points.append(point)
    if not rows:
        issues.append("No acquired scan images are available; inspect background/reference only.")
    if skipped:
        issues.append(f"{len(skipped)} missing images skipped explicitly; affected groups are partial.")
    partial = sum(not p["point_complete"] for p in points)
    if partial:
        issues.append(f"{partial} reconstructed groups were not complete points in points.csv.")
    saturated = sum(r["saturated_pixels"] > 0 for r in rows)
    if saturated:
        issues.append(f"{saturated} saturated frames retained; no saturation-based exclusions.")
    fields = list(metric_keys) + ["t_oa"]
    if recorded_policy == NORMALIZATION_POLICY:
        fields += ["t_ca", "ratio"]
    comparison = []
    if roi == recorded_roi:
        comparison += comparison_rows(rows, original_frames, ("point_index", "frame_index"),
                                      fields, "frames")
        comparison += comparison_rows([r for r in points if r["point_complete"]], saved_points,
                                      ("point_index",), fields+["oa_std", "ca_std", "oa_sem", "ca_sem"],
                                      "points")
        comparison += comparison_rows([dict(point_index=0, **asdict(ref_metrics))],
                                      [dict(point_index=0, **manifest["reference"].get("metrics", {}))],
                                      ("point_index",), list(metric_keys), "reference")
    return ImageAnalysis(session, manifest, roi, recorded_roi, bits, circle_radius, background,
                         reference, ref_metrics, ref_circle, rows, points, saved_points,
                         comparison, issues, skipped, stats)


def values(rows: list[dict], field: str) -> np.ndarray:
    return np.array([number(row.get(field)) for row in rows], dtype=float)


def add_relative_axis(ax, data, *, sample_count=20, label="Change from initial mean"):
    """SPR convention: a FIXED first-N baseline, never a moving average.

    A short/nonfinite initial window has no relative axis. Near-zero baselines
    use same-unit differences instead of numerically unstable percentages.
    """
    initial = np.asarray(data, dtype=float)[:sample_count]
    if sample_count < 1 or len(initial) != sample_count or not np.isfinite(initial).all():
        return None
    baseline = float(initial.mean())
    scale = max(1.0, float(np.max(np.abs(initial))))
    if abs(baseline) <= 1e-9 * scale:
        functions = (lambda y: y-baseline, lambda y: y+baseline)
        label += " (same units)"
    else:
        functions = (lambda y: 100*(y/baseline-1), lambda y: baseline*(1+y/100))
        label += " (%)"
    secondary = ax.secondary_yaxis("right", functions=functions)
    secondary.set_ylabel(f"{label}; N={sample_count}", fontsize=8)
    return secondary


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        if rows:
            fields = list(dict.fromkeys(k for row in rows for k in row))
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def export_analysis(result: ImageAnalysis, output_root: Path, *, figures=None,
                    dpi=180, settings=None) -> Path:
    """New exclusive directory per execution; never write into acquired data."""
    output_root = Path(output_root).resolve()
    if output_root == result.session or output_root.is_relative_to(result.session):
        raise ValueError("Analysis outputs must be outside the acquired session")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destination = output_root / result.session.name / "zscan_analysis_v2" / stamp
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in (("frames_recomputed", result.frames), ("points_recomputed", result.points),
                       ("online_comparison", result.comparison),
                       ("skipped_frames", result.skipped_frames)):
        _write_csv(destination / f"{name}.csv", rows)
    for name, figure in (figures or {}).items():
        figure.savefig(destination / f"{name}.png", dpi=dpi, bbox_inches="tight")
    hashes = {}
    for name in ("manifest.json", "frames.csv", "points.csv", "background.npy", "reference.npy"):
        path = result.session / name
        if path.is_file():
            hashes[name] = _hash(path)
    provenance = dict(
        application_version=APP_VERSION, analysis_version="zscan_analysis_v2",
        created_at=datetime.now().astimezone().isoformat(), session=str(result.session),
        acquisition_version=result.manifest["metadata"].get("app_version"),
        recorded_roi=asdict(result.recorded_roi), analysis_roi=asdict(result.roi),
        bit_depth=result.bit_depth, circle_radius_px=result.circle_radius,
        settings=settings or {}, issues=result.issues, source_sha256=hashes,
        raw_image_stats=result.source_stats,
        software_sha256={name: _hash(Path(__file__).parent / name)
                         for name in ("analysis.py", "post_analysis.py")},
        reduction="signed raw-dark; full-frame OA; fixed CA; both divided by OA_ref; CA/OA ratio of averaged signals",
        normalization_policy=NORMALIZATION_POLICY,
        recorded_normalization_policy=result.manifest["metadata"].get("normalization_policy"),
        saturation_policy="retain and flag all saturated images",
    )
    (destination / "analysis.json").write_text(json.dumps(provenance, indent=2),
                                             encoding="utf-8")
    return destination
