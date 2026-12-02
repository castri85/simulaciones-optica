"""Offline beam display: sensor-value peaks and marginal spatial sections.

No normalization, smoothing or rescaling of the measured pixel arrays is used.
The color map is display-only; profile lines are signed raw-background DN,
through the brightest corrected pixel (not a sum over rows/columns).
"""
from __future__ import annotations

import numpy as np

BEAM_COLORMAP = "turbo"


def beam_statistics(raw, background):
    raw = np.asarray(raw)
    dark = np.asarray(background)
    if raw.ndim != 2 or raw.size == 0 or raw.shape != dark.shape:
        raise ValueError("Raw image and background must be nonempty matching 2D arrays")
    if not np.isfinite(raw).all() or not np.isfinite(dark).all():
        raise ValueError("Beam pixels must be finite")
    corrected = raw.astype(np.float64) - dark.astype(np.float64)
    raw_y, raw_x = map(int, np.unravel_index(np.argmax(raw), raw.shape))
    y, x = map(int, np.unravel_index(np.argmax(corrected), corrected.shape))
    return dict(raw_max_dn=float(raw[raw_y, raw_x]), raw_max_x_px=raw_x, raw_max_y_px=raw_y,
                corrected_max_dn=float(corrected[y, x]), profile_x_px=x, profile_y_px=y)


def draw_beam_profiles(figure, spec, raw, background, *, title="Beam",
                       cmap=BEAM_COLORMAP, vmin=None, vmax=None, roi=None):
    """Place a horizontal section above the beam and a vertical one beside it."""
    from matplotlib.patches import Circle, Rectangle
    from matplotlib.ticker import MaxNLocator
    from mpl_toolkits.axes_grid1 import make_axes_locatable

    stats = beam_statistics(raw, background)
    corrected = np.asarray(raw, dtype=float) - np.asarray(background, dtype=float)
    x, y = stats["profile_x_px"], stats["profile_y_px"]
    beam = figure.add_subplot(spec)
    divider = make_axes_locatable(beam)
    horizontal = divider.append_axes("top", size="28%", pad=0.07, sharex=beam)
    vertical = divider.append_axes("right", size="28%", pad=0.07, sharey=beam)
    image = beam.imshow(corrected, cmap=cmap, origin="upper", vmin=vmin, vmax=vmax,
                        interpolation="nearest", aspect="equal")
    beam.set(xlabel="Sensor X (px)", ylabel="Sensor Y (px)")
    # Keep physical X/Y pixel aspect when the canvas is resized.
    beam.set_aspect("equal", adjustable="box")
    horizontal.plot(np.arange(corrected.shape[1]), corrected[y, :], color="#2563eb", lw=0.9)
    vertical.plot(corrected[:, x], np.arange(corrected.shape[0]), color="#dc2626", lw=0.9)
    horizontal.set_ylabel("DN", fontsize=7)
    horizontal.set_title(title, fontsize=9)
    vertical.set_xlabel("DN", fontsize=7)
    horizontal.tick_params(labelbottom=False, labelsize=7, top=False, right=False)
    vertical.tick_params(labelleft=False, labelsize=7, top=False, right=False)
    # Narrow marginal panels need few ticks; do not overlap DN with a 1e3 offset.
    vertical.ticklabel_format(axis="x", style="plain", useOffset=False)
    vertical.xaxis.set_major_locator(MaxNLocator(nbins=2, prune="both"))
    horizontal.ticklabel_format(axis="y", style="sci", scilimits=(-3, 3))
    for ax in (beam, horizontal, vertical):
        ax.grid(alpha=0.15)
        ax.tick_params(labelsize=7)
    beam.axhline(y, color="#60a5fa", lw=0.65, alpha=0.8, ls="--")
    beam.axvline(x, color="#fca5a5", lw=0.65, alpha=0.8, ls="--")
    beam.plot(x, y, marker="+", ms=7, color="white", mew=1)
    beam.text(0.02, 0.98,
              f"Max raw: {stats['raw_max_dn']:g} DN\n"
              f"Max corrected: {stats['corrected_max_dn']:g} DN\n"
              f"Sections: X={x}, Y={y} px",
              transform=beam.transAxes, va="top", fontsize=7, color="#111827",
              bbox=dict(facecolor="white", alpha=0.85, edgecolor="none", pad=2))
    if roi is not None:
        aperture = (Circle((roi["x"], roi["y"]), roi["radius"], fill=False, ec="#22d3ee", lw=1)
                    if "radius" in roi else
                    Rectangle((roi["x"]-0.5, roi["y"]-0.5), roi["width"], roi["height"],
                              fill=False, ec="#22d3ee", lw=1))
        beam.add_patch(aperture)
    return dict(image=image, beam=beam, horizontal=horizontal, vertical=vertical,
                statistics=stats)
