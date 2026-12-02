"""Folder-independent offline OA/OA_ref and CA/OA_ref analysis."""
from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from time import perf_counter

import numpy as np

from .analysis import NORMALIZATION_POLICY, Roi, CircleRoi, TrackingCircleRoi, analyze, maximum_integral_circle
from .post_analysis import analyze_session, discover_sessions, select_session, session_path, load_raw
from .beam_view import draw_beam_profiles


def measurement_folder_name(manifest):
    """Use the sample label as a safe Windows folder, or the measurement date."""
    created = str(manifest.get("created_at") or "")
    match = re.match(r"^(\d{4}-\d{2}-\d{2})", created)
    fallback = match.group(1) if match else datetime.now().strftime("%Y-%m-%d")
    label = str(manifest.get("metadata", {}).get("sample") or "").strip()
    if label.casefold() in {"", "sample"}:
        label = fallback
    label = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", label).strip(" .")[:90].rstrip(" .")
    if not label:
        label = fallback
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", label, re.I):
        label = "muestra_" + label
    return label


def unique_result_folder(parent, name):
    """Create an exact name first; append _02, _03, ... for collisions."""
    parent = Path(parent)
    parent.mkdir(parents=True, exist_ok=True)
    for index in range(1, 10001):
        candidate = parent / (name if index == 1 else f"{name}_{index:02d}")
        try:
            candidate.mkdir(exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError(f"No hay nombre disponible para {name!r} en {parent}")


class RoiSelectionCancelled(ValueError):
    """Operator declined the manual ROI before image analysis."""


def select_circular_aperture(project, folder, mode, radius, x=None, y=None, *, ask=None, on_preview=None):
    """Choose and confirm a single fixed circle using the initial reference."""
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle
    if on_preview is None:
        from IPython.display import display
        on_preview = display
    ask = input if ask is None else ask
    session = select_session(Path(project), folder)
    doc = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    raw = load_raw(session_path(session, doc["reference"]["image_path"]))
    dark = load_raw(session_path(session, doc["background"]["image_path"]))
    saved = Roi(**doc["metadata"]["closed_roi"])
    if str(mode).lower() in {"automatico", "automático", "auto"}:
        reference_circle, local_centroid = maximum_integral_circle(raw, dark, radius)
        x, y = reference_circle.x, reference_circle.y
    elif str(mode).lower() == "manual":
        x = saved.x + (saved.width - 1) / 2 if x is None else float(x)
        y = saved.y + (saved.height - 1) / 2 if y is None else float(y)
    else:
        raise ValueError("CA_MODE debe ser 'manual' o 'automatico'.")
    selected = (TrackingCircleRoi(float(x), float(y), float(radius))
                if str(mode).lower() in {"automatico", "automático", "auto"}
                else CircleRoi(float(x), float(y), float(radius)))
    selected.slices_for(raw.shape)
    corrected = raw.astype(float) - dark
    low, high = np.percentile(corrected, [0.5, 99.5])
    fig, ax = plt.subplots(figsize=(9, 6), constrained_layout=True)
    ax.imshow(corrected, cmap="gray", vmin=low, vmax=max(high, low + 1))
    ax.add_patch(Circle((selected.x, selected.y), selected.radius, fill=False, color="#009E73", linewidth=2))
    ax.plot(selected.x, selected.y, "+", color="#D55E00")
    ax.set(title=f"CA circular · centro ({selected.x:.1f}, {selected.y:.1f}) · radio {selected.radius:g} px", xlabel="X (px)", ylabel="Y (px)")
    if getattr(selected, "tracking", False):
        ax.plot(*local_centroid, "x", color="#0072B2", label="Centroide dentro del círculo")
        ax.legend()
    try:
        on_preview(fig)
        answer = ask("¿Confirma este ROI circular? [sí/no]: ").strip().casefold()
        if answer not in {"sí", "si", "s", "sim", "yes", "y"}:
            raise RoiSelectionCancelled("ROI no confirmado; ajuste los parámetros y vuelva a ejecutar.")
    finally:
        plt.close(fig)
    return selected


def parse_roi_size(value):
    if isinstance(value, str):
        parts = re.split(r"[xX×,\s]+", value.strip())
    else:
        parts = list(value)
    if len(parts) != 2:
        raise ValueError("Introduzca ancho x alto en píxeles, por ejemplo 30x30 o 40x40.")
    if any(not str(part).isdigit() for part in parts):
        raise ValueError("Ancho y alto deben ser enteros positivos.")
    width, height = map(int, parts)
    if min(width, height) <= 0:
        raise ValueError("Ancho y alto deben ser mayores que cero.")
    return width, height


def centered_roi(saved_roi, size, shape):
    """Keep the original center to within half a pixel when parity differs."""
    width, height = parse_roi_size(size)
    x = math.floor(saved_roi.x + (saved_roi.width - width) / 2 + 0.5)
    y = math.floor(saved_roi.y + (saved_roi.height - height) / 2 + 0.5)
    if x < 0 or y < 0 or x + width > shape[1] or y + height > shape[0]:
        raise ValueError("Ese tamaño sale del sensor manteniendo el centro original. Elija uno menor.")
    return Roi(x, y, width, height)


def configure_closed_aperture(*, mode=None, size=None, ask=None):
    """Notebook opening choice, shared by single-folder and batch analysis."""
    if mode is not None:
        selected_mode = str(mode).strip().casefold()
        if selected_mode in {"guardado", "saved", "g"}:
            return dict(mode="saved", size=None)
        if selected_mode in {"manual", "m"}:
            return dict(mode="manual", size=parse_roi_size(size))
        if selected_mode not in {"preguntar", "ask", ""}:
            raise ValueError("CA_MODE debe ser guardado, manual o preguntar.")
    ask = input if ask is None else ask
    while True:
        mode = ask("Close aperture: guardado o manual [guardado]: ").strip().casefold()
        if mode in {"", "guardado", "saved", "g"}:
            return dict(mode="saved", size=None)
        if mode in {"manual", "m"}:
            while True:
                try:
                    size = parse_roi_size(ask("Tamaño CA centrado en el ROI original (ancho x alto, p. ej. 30x30): "))
                    return dict(mode="manual", size=size)
                except ValueError as error:
                    print(error)
        print("Seleccione guardado o manual.")


def preview_closed_aperture(session, saved, selected):
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    session = Path(session)
    doc = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    raw = load_raw(session_path(session, doc["reference"]["image_path"]))
    dark = load_raw(session_path(session, doc["background"]["image_path"]))
    image = raw.astype(float) - dark
    low, high = np.percentile(image, [0.5, 99.5])
    if high <= low:
        high = low + 1
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.5), constrained_layout=True)
    for ax in axes:
        ax.imshow(image, cmap="gray", vmin=low, vmax=high, origin="upper")
        for roi, color, label, line in ((saved, "#D55E00", "ROI guardado", "--"),
                                         (selected, "#009E73", "CA manual propuesto", "-")):
            ax.add_patch(Rectangle((roi.x - 0.5, roi.y - 0.5), roi.width, roi.height,
                                   fill=False, edgecolor=color, linewidth=1.8,
                                   linestyle=line, label=label))
        ax.set_xlabel("X (px)")
        ax.set_ylabel("Y (px)")
    center_x = saved.x + (saved.width - 1) / 2
    center_y = saved.y + (saved.height - 1) / 2
    margin = max(saved.width, saved.height, selected.width, selected.height) * 0.75 + 5
    axes[1].set_xlim(max(-0.5, center_x - margin), min(image.shape[1] - 0.5, center_x + margin))
    axes[1].set_ylim(min(image.shape[0] - 0.5, center_y + margin), max(-0.5, center_y - margin))
    axes[0].set_title("Referencia − background")
    axes[1].set_title(f"CA propuesto: {selected.width} × {selected.height} px")
    axes[1].legend(loc="best", fontsize=8)
    fig.suptitle(session.name)
    return fig


def confirm_closed_aperture(project, folder, options, *, ask=None, on_preview=None):
    """Preview and explicitly confirm each session's manual CA before analysis."""
    if options["mode"] == "saved":
        return None
    if options["mode"] != "manual":
        raise ValueError("Modo CA debe ser saved o manual.")
    import matplotlib.pyplot as plt
    if on_preview is None:
        from IPython.display import display
        on_preview = display
    ask = input if ask is None else ask
    session = select_session(Path(project), folder)
    doc = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    saved = Roi(**doc["metadata"]["closed_roi"])
    shape = tuple(doc["reference"]["shape"])
    size = options["size"]
    while True:
        try:
            selected = centered_roi(saved, size, shape)
        except ValueError as error:
            print(error)
            size = ask("Nuevo tamaño ancho x alto (o cancelar): ")
            if str(size).strip().casefold() in {"cancelar", "cancel", "c"}:
                raise RoiSelectionCancelled("Selección CA cancelada.")
            continue
        fig = preview_closed_aperture(session, saved, selected)
        try:
            on_preview(fig)
            while True:
                answer = ask("¿Confirma este ROI? [sí / no / cancelar]: ").strip().casefold()
                if answer in {"sí", "si", "s", "sim", "yes", "y"}:
                    return selected
                if answer in {"cancelar", "cancel", "c"}:
                    raise RoiSelectionCancelled("Selección CA cancelada.")
                if answer in {"no", "n", "não", "nao"}:
                    size = ask("Nuevo tamaño ancho x alto (o cancelar): ")
                    if str(size).strip().casefold() in {"cancelar", "cancel", "c"}:
                        raise RoiSelectionCancelled("Selección CA cancelada.")
                    break
        finally:
            plt.close(fig)


def open_measurement(project, folder, *, progress=None, allow_png_fallback=False, roi_override=None,
                     compare_fixed_circle=False):
    """Accept a session name, any full session path, or its manifest file."""
    session = select_session(Path(project), folder)
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    for key in ("background", "reference"):
        entry = manifest.get(key)
        if not entry or not entry.get("image_path"):
            raise ValueError(f"{session.name}: falta {key} en esta sesión.")
        image = session_path(session, entry["image_path"])
        if not image.is_file():
            raise FileNotFoundError(f"Falta la imagen de {key}: {image}")
    if not (session / "frames.csv").is_file():
        raise FileNotFoundError(f"Falta frames.csv en {session}")
    result = analyze_session(session, progress=progress,
                             allow_png_fallback=allow_png_fallback, roi_override=roi_override,
                             compare_fixed_circle=compare_fixed_circle)
    if not result.frames:
        raise ValueError(f"{session.name}: hay calibraciones, pero no imágenes del barrido.")
    if result.reference_metrics.oa <= 0:
        raise ValueError("OA de referencia debe ser positiva para calcular los cocientes.")
    return result


def transmittance_rows(result, *, include_partial=True):
    rows = []
    oa_ref = result.reference_metrics.oa
    for point in result.points:
        if not include_partial and not point["point_complete"]:
            continue
        oa, ca = float(point["oa"]), float(point["ca"])
        rows.append(dict(
            point_index=point["point_index"],
            z_commanded_mm=point["z_commanded_mm"], z_actual_mm=point["z_actual_mm"],
            frame_count=point["frame_count"], point_complete=point["point_complete"],
            oa_counts=oa, ca_counts=ca,
            oa_over_oa_ref=oa / oa_ref, ca_over_oa_ref=ca / oa_ref,
            ca_over_oa=ca / oa if oa else float("nan"),
            oa_sem_over_oa_ref=point["oa_sem"] / oa_ref,
            ca_sem_over_oa_ref=point["ca_sem"] / oa_ref,
            ca_roi_x=point.get("ca_roi_x", getattr(result.roi, "x", None)),
            ca_roi_y=point.get("ca_roi_y", getattr(result.roi, "y", None)),
            ca_centroid_x=point.get("ca_centroid_x"), ca_centroid_y=point.get("ca_centroid_y"),
            saturated_pixels=point["saturated_pixels"],
        ))
        if "ca_fixed" in point:
            fixed = float(point["ca_fixed"])
            rows[-1].update(ca_fixed_counts=fixed, ca_fixed_over_oa_ref=fixed / oa_ref,
                            ca_fixed_over_oa=fixed / oa if oa else float("nan"))
    if not rows:
        raise ValueError("No hay posiciones para graficar. Pruebe INCLUDE_PARTIAL_POINTS = True.")
    return rows


def measurement_image_examples(result, *, integral="oa"):
    """Actual individual RAW frames at the minimum/maximum signed integral."""
    if integral not in {"oa", "ca"}:
        raise ValueError("La integral de selección debe ser oa o ca.")
    minimum = min(result.frames, key=lambda row: row[integral])
    maximum = max(result.frames, key=lambda row: row[integral])
    reference = result.manifest["reference"]
    return dict(session=str(result.session), integral=integral,
                roi=asdict(result.roi),
                images=[dict(kind="Referencia", path=reference["image_path"],
                             z_actual_mm=reference.get("z_actual_mm"),
                             oa=result.reference_metrics.oa, ca=result.reference_metrics.ca,
                             roi=asdict(result.roi)),
                        *[dict(kind=kind, path=row["source_path"].replace("\\", "/"), z_actual_mm=row["z_actual_mm"],
                               point_index=row["point_index"], frame_index=row["frame_index"],
                               oa=row["oa"], ca=row["ca"],
                               roi=dict(asdict(result.roi), x=row.get("ca_roi_x", result.roi.x),
                                        y=row.get("ca_roi_y", result.roi.y)))
                          for kind, row in (("Mínima integral", minimum), ("Máxima integral", maximum))]])


def plot_measurement_images(examples):
    import matplotlib.pyplot as plt

    session = Path(examples["session"])
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    background = load_raw(session_path(session, manifest["background"]["image_path"]))
    raw_images = [load_raw(session_path(session, item["path"])) for item in examples["images"]]
    arrays = [raw.astype(float)-background for raw in raw_images]
    low = min(float(np.min(array)) for array in arrays)
    high = max(float(np.max(array)) for array in arrays)
    if high <= low:
        high = low + 1
    # AxesDivider marginals require explicit outer margins for titles/tick labels.
    fig = plt.figure(figsize=(15, 4.8))
    grid = fig.add_gridspec(1, 3, left=0.05, right=0.90, bottom=0.16,
                          top=0.78, wspace=0.4)
    views = []
    for i, (raw, item) in enumerate(zip(raw_images, examples["images"])):
        roi_data = item.get("roi", examples["roi"])
        z = item["z_actual_mm"]
        z_label = "no Z" if z is None else f"Z = {z:.4f} mm"
        view = draw_beam_profiles(fig, grid[0, i], raw, background,
                                  title=f"{item['kind']} · {z_label}",
                                  vmin=low, vmax=high, roi=roi_data)
        item["pixel_statistics"] = view["statistics"]
        views.append(view)
    fig.colorbar(views[0]["image"], cax=fig.add_axes((0.93, 0.20, 0.014, 0.54)),
                 label="Corrected intensity (DN) · shared scale")
    fig.suptitle(f"{session.name}\nExtremos por {examples['integral'].upper()} de imágenes individuales", fontsize=11)
    return fig


def export_measurement_images(examples, figure, destination, *, save_png=False, dpi=500):
    destination = Path(destination)
    with (destination / "imagenes_seleccionadas.json").open("x", encoding="utf-8") as f:
        json.dump(examples, f, indent=2, ensure_ascii=False)
    if save_png:
        figure.savefig(destination / "referencia_minimo_maximo.png", dpi=dpi, facecolor="white")


EDITORIAL_SIZE = (11.5, 8.5)
EDITORIAL_DPI = 500


def _plot_measurement(rows, sample, reference_z, ca_baseline, *, figure_size=EDITORIAL_SIZE, image_examples=None):
    import matplotlib.pyplot as plt

    z = np.array([r["z_actual_mm"] for r in rows])
    # Editorial conventions from the SPR #4 notebook, with SPR #6 export DPI.
    style = {"font.family": "DejaVu Sans", "font.size": 12,
             "axes.labelsize": 14, "axes.titlesize": 14,
             "axes.labelweight": "bold", "axes.titleweight": "bold",
             "axes.linewidth": 1.0, "lines.linewidth": 1.5,
             "legend.fontsize": 11, "xtick.labelsize": 12, "ytick.labelsize": 12,
             "xtick.direction": "in", "ytick.direction": "in",
             "xtick.top": True, "ytick.right": True,
             "xtick.major.size": 5, "ytick.major.size": 5,
             "xtick.minor.size": 3, "ytick.minor.size": 3,
             "figure.dpi": 140, "figure.facecolor": "white", "axes.facecolor": "white",
             "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none"}
    with plt.rc_context(style):
        fig = plt.figure(figsize=figure_size, constrained_layout=True)
        grid = fig.add_gridspec(3, 2, width_ratios=(1.5, 1)) if image_examples else fig.add_gridspec(3, 1)
        axes = []
        for i in range(3):
            axes.append(fig.add_subplot(grid[i, 0], sharex=axes[0] if axes else None))
        fig.suptitle(f"Z-scan · {sample}", fontweight="bold")
    for ax, field, sem_field, color, label, baseline in (
        (axes[0], "oa_over_oa_ref", "oa_sem_over_oa_ref", "#0072B2", "OA / OA_ref", 1.0),
        (axes[1], "ca_over_oa_ref", "ca_sem_over_oa_ref", "#D55E00", "CA / OA_ref", ca_baseline),
        (axes[2], "ca_over_oa", None, "#7B2CBF", "CA / OA", ca_baseline),
    ):
        values = np.array([r[field] for r in rows])
        ax.plot(z, values, "o-", color=color, lw=1.5, ms=3, label=label)
        if sem_field is not None:
            sem = np.array([r[sem_field] for r in rows])
            ax.fill_between(z, values - sem, values + sem, color=color, alpha=0.15,
                            label="± SEM")
        partial = np.array([not r["point_complete"] for r in rows])
        if partial.any():
            ax.scatter(z[partial], values[partial], marker="x", color="black",
                       zorder=4, label="Posición parcial")
        ax.axhline(baseline, color="0.5", ls="--", lw=1)
        if reference_z is not None:
            ax.axvline(reference_z, color="0.5", ls=":", lw=1, label="Z de referencia")
        ax.set_ylabel(label, fontsize=14, fontweight="bold")
        ax.minorticks_on()
        ax.tick_params(which="both", direction="in", top=True, right=True, labelsize=12)
        ax.grid(True, which="major", color="0.72", linewidth=0.65, alpha=0.55)
        ax.grid(True, which="minor", color="0.86", linewidth=0.45, alpha=0.4)
        ax.legend(fontsize=9, frameon=False, loc="best", ncol=3)
        for spine in ax.spines.values():
            spine.set_visible(True)
            spine.set_linewidth(1.0)
            spine.set_color("black")
    axes[-1].set_xlabel("Desplazamiento Z real (mm)", fontsize=14, fontweight="bold")
    for ax in axes[:-1]:
        ax.tick_params(labelbottom=False)
    for ax in axes[1:]:
        ax.ticklabel_format(axis="y", style="sci", scilimits=(-3, 3), useOffset=False)
    if image_examples:
        session = Path(image_examples["session"])
        doc = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
        dark = load_raw(session_path(session, doc["background"]["image_path"]))
        raw_images = [load_raw(session_path(session, item["path"])) for item in image_examples["images"]]
        images = [raw.astype(float)-dark for raw in raw_images]
        low = min(float(np.min(a)) for a in images)
        high = max(float(np.max(a)) for a in images)
        # Reserve space for marginal sections; automatic layout only sees the
        # central beam axes and can overlap neighboring rows and the suptitle.
        fig.set_layout_engine(None)
        fig.subplots_adjust(left=0.10, right=0.88, top=0.89, bottom=0.09,
                            hspace=0.65, wspace=0.30)
        views = []
        for i, (raw, item) in enumerate(zip(raw_images, image_examples["images"])):
            aperture = item.get("roi", image_examples["roi"])
            zvalue = item.get("z_actual_mm")
            zlabel = f" · Z = {zvalue:.3f} mm" if zvalue is not None else ""
            view = draw_beam_profiles(fig, grid[i, 1], raw, dark,
                                      title=f"{item['kind']}{zlabel}", roi=aperture,
                                      vmin=low, vmax=max(high, low+1))
            item["pixel_statistics"] = view["statistics"]
            views.append(view)
        fig.colorbar(views[0]["image"], cax=fig.add_axes((0.92, 0.22, 0.014, 0.52)),
                     label="Corrected intensity (DN) · shared scale")
    return fig


def plot_transmittance(result, rows, *, figure_size=EDITORIAL_SIZE, image_examples=None):
    return _plot_measurement(rows, result.manifest["metadata"].get("sample", result.session.name),
                             result.manifest["reference"].get("z_actual_mm"),
                             result.reference_metrics.ca / result.reference_metrics.oa,
                             figure_size=figure_size, image_examples=image_examples)


def _save_editorial(figure, destination, *, dpi=EDITORIAL_DPI):
    # Keep the exact physical canvas size; constrained_layout handles label margins.
    figure.savefig(destination / "transmitancia_vs_z.png", dpi=dpi, facecolor="white")


def export_transmittance(result, rows, figure, output_root, *, dpi=EDITORIAL_DPI, save_png=False,
                         folder_name=None):
    root = Path(output_root).resolve()
    if root == result.session or root.is_relative_to(result.session):
        raise ValueError("Guarde los resultados fuera de la carpeta de datos adquiridos.")
    destination = unique_result_folder(root, folder_name or measurement_folder_name(result.manifest))
    with (destination / "transmitancia_vs_z.csv").open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    if save_png:
        _save_editorial(figure, destination, dpi=dpi)
    _write_tracking_positions(result.frames, destination)
    summary = dict(session=result.session.name, source_session=str(result.session),
                   images=len(result.frames), positions=len(rows),
                   complete_positions=sum(r["point_complete"] for r in rows),
                   reference_oa_counts=result.reference_metrics.oa,
                   reference_z_actual_mm=result.manifest["reference"].get("z_actual_mm"),
                   normalization_policy=NORMALIZATION_POLICY,
                   recorded_roi=asdict(result.recorded_roi), analysis_roi=asdict(result.roi),
                   formulas=dict(oa_over_oa_ref="OA(z)/OA_ref", ca_over_oa_ref="CA(z)/OA_ref"),
                   figure_size_inches=list(figure.get_size_inches()), export_dpi=dpi, save_png=save_png,
                   panels=["OA/OA_ref", "CA/OA_ref", "CA/OA"], issues=result.issues)
    with (destination / "resumen.json").open("x", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    return destination


def _write_tracking_positions(frames, destination):
    positions = [dict(point_index=r["point_index"], frame_index=r["frame_index"],
                      z_actual_mm=r["z_actual_mm"], ca_roi_x=r["ca_roi_x"], ca_roi_y=r["ca_roi_y"],
                      ca_centroid_x=r["ca_centroid_x"], ca_centroid_y=r["ca_centroid_y"],
                      ca_counts=r["ca"]) for r in frames if "ca_roi_x" in r]
    if positions:
        with (Path(destination) / "centros_ca_por_imagen.csv").open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(positions[0]))
            writer.writeheader()
            writer.writerows(positions)


def measurement_catalog(project, *, hardware_only=True):
    """Number chronological sessions with images and saved calibrations, from 1."""
    catalog = []
    for entry in discover_sessions(Path(project)):
        session = Path(entry["directory"])
        manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
        if hardware_only and manifest["metadata"].get("device_mode") != "Hardware":
            continue
        if not entry["frames"]:
            continue
        if not all(manifest.get(key) and session_path(session, manifest[key]["image_path"]).is_file()
                   for key in ("background", "reference")):
            continue
        catalog.append(dict(number=len(catalog) + 1, **entry,
                            sample=manifest["metadata"].get("sample", "")))
    return catalog


def analyze_measurement_range(project, first, last, *, catalog=None, progress=print,
                              on_measurement=None, roi_selector=None, image_integral="oa",
                              on_failure=None):
    """Inclusive, one-based folder range. Catalog can be frozen by the notebook."""
    catalog = measurement_catalog(project) if catalog is None else catalog
    if not (isinstance(first, int) and isinstance(last, int) and
            1 <= first <= last <= len(catalog)):
        raise ValueError(f"Intervalo inválido: use 1 <= inicio <= fin <= {len(catalog)}.")
    selected = catalog[first - 1:last]
    curves, failures = [], []
    for entry in selected:
        progress(f"Medida {entry['number']}: {entry['name']}")
        started = perf_counter()
        def image_progress(done, total):
            elapsed = perf_counter() - started
            eta = (f" · restante aprox. {elapsed * (total - done) / done:.0f} s"
                   if done else "")
            progress(f"Medida {entry['number']} · imágenes {done}/{total}{eta}")
        try:
            roi = roi_selector(entry) if roi_selector is not None else None
        except RoiSelectionCancelled:
            progress("Lote detenido por el usuario antes de analizar el ROI rechazado.")
            break
        try:
            result = open_measurement(project, entry["directory"], roi_override=roi,
                                      progress=image_progress)
            rows = transmittance_rows(result)
        except (ValueError, FileNotFoundError, KeyError) as error:
            failure = dict(number=entry["number"], folder=entry["name"], error=str(error))
            failures.append(failure)
            if on_failure is not None:
                on_failure(failure)
            progress(f"No se pudo analizar: {error}")
        else:
            curve = dict(entry=entry, rows=rows,
                         tracking_frames=[r for r in result.frames if "ca_roi_x" in r],
                         image_examples=measurement_image_examples(result, integral=image_integral),
                         reference_z=result.manifest["reference"].get("z_actual_mm"),
                         recorded_roi=asdict(result.recorded_roi), analysis_roi=asdict(result.roi),
                         reference_ca_fraction=result.reference_metrics.ca / result.reference_metrics.oa)
            curves.append(curve)
            if on_measurement is not None:
                on_measurement(curve)
    if not curves:
        raise ValueError(f"No se pudo analizar ninguna carpeta del intervalo: {failures}")
    return curves, failures


def analyze_measurement_range_live(project, first, last, output_root, *, catalog=None,
                                   figure_size=EDITORIAL_SIZE, dpi=EDITORIAL_DPI,
                                   save_png=False, on_figure=None, progress=print,
                                   block_size=5, confirm_next_block=None, roi_selector=None,
                                   show_images=False, image_integral="oa"):
    """Display/export each folder before starting the next folder's analysis."""
    import matplotlib.pyplot as plt

    catalog = measurement_catalog(project) if catalog is None else catalog
    if not isinstance(block_size, int) or block_size < 1:
        raise ValueError("block_size debe ser un entero positivo.")
    if not (1 <= first <= last <= len(catalog)):
        raise ValueError(f"Seleccione un intervalo entre 1 y {len(catalog)}.")
    destination = unique_result_folder(Path(output_root) / "lotes_transmitancia",
                                       datetime.now().strftime("%Y-%m-%d"))

    def completed(curve):
        # Record each completed analysis immediately, including within the current block.
        curves.append(curve)
        entry, rows = curve["entry"], curve["rows"]
        fig = _plot_measurement(rows, f"M{entry['number']} · {entry['sample']}",
                                curve["reference_z"], curve["reference_ca_fraction"],
                                figure_size=figure_size, image_examples=curve["image_examples"] if show_images else None)
        manifest = json.loads((Path(entry["directory"]) / "manifest.json").read_text(encoding="utf-8"))
        individual = unique_result_folder(destination, measurement_folder_name(manifest))
        curve["output_folder"] = individual.name
        try:
            with (individual / "transmitancia_vs_z.csv").open("x", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            if save_png:
                _save_editorial(fig, individual, dpi=dpi)
            with (individual / "roi_analisis.json").open("x", encoding="utf-8") as f:
                json.dump(dict(session=entry["name"], recorded_roi=curve["recorded_roi"],
                               analysis_roi=curve["analysis_roi"]), f, indent=2)
            _write_tracking_positions(curve["tracking_frames"], individual)
            if on_figure is not None:
                on_figure(fig)
            if show_images:
                with (individual / "imagenes_seleccionadas.json").open("x", encoding="utf-8") as f:
                    json.dump(curve["image_examples"], f, indent=2, ensure_ascii=False)
            progress(f"Figura lista: medida {entry['number']} · {entry['name']}")
        finally:
            plt.close(fig)

    progress(f"Resultados del lote: {destination}")
    curves, failures = [], []
    interrupted = False
    try:
        for start in range(first, last + 1, block_size):
            end = min(start + block_size - 1, last)
            if start > first and confirm_next_block is not None and not confirm_next_block(start, end):
                progress("Lote detenido al terminar el bloque anterior.")
                break
            progress(f"Bloque: medidas {start} a {end}")
            group, errors = analyze_measurement_range(project, start, end, catalog=catalog,
                    progress=progress, on_measurement=completed, roi_selector=roi_selector,
                    image_integral=image_integral, on_failure=failures.append)
            if len(group) + len(errors) < end - start + 1:
                break  # Manual ROI selection cancelled within this block.
    except KeyboardInterrupt:
        interrupted = True
        progress("Análisis interrumpido. Se conservan las carpetas ya terminadas.")
        next_number = curves[-1]["entry"]["number"] + 1 if curves else first
        progress(f"Para continuar, use MEDIDA_INICIAL = {next_number}.")
    all_rows = [dict(measurement_number=c["entry"]["number"], session=c["entry"]["name"],
                     sample=c["entry"]["sample"], **row) for c in curves for row in c["rows"]]
    with (destination / "todas_las_curvas.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(all_rows[0]) if all_rows else
                                ["measurement_number", "session", "sample", "z_actual_mm",
                                 "oa_over_oa_ref", "ca_over_oa_ref", "ca_over_oa"])
        writer.writeheader()
        writer.writerows(all_rows)
    with (destination / "carpetas_y_errores.json").open("x", encoding="utf-8") as f:
        json.dump(dict(measurements=[dict(c["entry"], output_folder=c.get("output_folder")) for c in curves], failures=failures,
                       interrupted=interrupted, completed_measurements=len(curves),
                       normalization_policy=NORMALIZATION_POLICY,
                       figure_size_inches=list(figure_size), export_dpi=dpi, save_png=save_png,
                       panels=["OA/OA_ref", "CA/OA_ref", "CA/OA"]), f, indent=2, ensure_ascii=False)
    return curves, failures, destination


def export_measurement_range(curves, failures, output_root, *, figure_size=EDITORIAL_SIZE,
                             dpi=EDITORIAL_DPI, save_png=False):
    """Export one independent three-panel article figure per measurement."""

    destination = unique_result_folder(Path(output_root) / "lotes_transmitancia",
                                       datetime.now().strftime("%Y-%m-%d"))
    all_rows, figures = [], []
    for curve in curves:
        entry, rows = curve["entry"], curve["rows"]
        fig = _plot_measurement(rows, f"M{entry['number']} · {entry['sample']}",
                                curve.get("reference_z"), curve.get("reference_ca_fraction", np.nan),
                                figure_size=figure_size)
        manifest = json.loads((Path(entry["directory"]) / "manifest.json").read_text(encoding="utf-8"))
        individual = unique_result_folder(destination, measurement_folder_name(manifest))
        curve["output_folder"] = individual.name
        if save_png:
            _save_editorial(fig, individual, dpi=dpi)
        with (individual / "transmitancia_vs_z.csv").open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        figures.append(fig)
        all_rows.extend(dict(measurement_number=entry["number"], session=entry["name"],
                             sample=entry["sample"], **row) for row in rows)
    with (destination / "todas_las_curvas.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(all_rows[0]))
        writer.writeheader()
        writer.writerows(all_rows)
    with (destination / "carpetas_y_errores.json").open("x", encoding="utf-8") as f:
        json.dump(dict(measurements=[dict(curve["entry"], output_folder=curve.get("output_folder")) for curve in curves], failures=failures,
                       normalization_policy=NORMALIZATION_POLICY,
                       figure_size_inches=list(figure_size), export_dpi=dpi, save_png=save_png,
                       panels=["OA/OA_ref", "CA/OA_ref", "CA/OA"]), f, indent=2, ensure_ascii=False)
    return figures, destination
