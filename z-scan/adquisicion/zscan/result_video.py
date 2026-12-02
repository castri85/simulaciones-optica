"""Make a video from previously exported Z-scan result figures, without modifying them."""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .transmittance import unique_result_folder


def result_figures(folder):
    """Find composite result PNGs; order by recorded acquisition session when available."""
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de resultados: {folder}")
    figures = []
    for image in folder.rglob("transmitancia_vs_z.png"):
        provenance = image.parent / "roi_analisis.json"
        session = ""
        if provenance.is_file():
            session = str(json.loads(provenance.read_text(encoding="utf-8")).get("session") or "")
        elif (image.parent / "resumen.json").is_file():
            session = str(json.loads((image.parent / "resumen.json").read_text(encoding="utf-8")).get("session") or "")
        figures.append(dict(path=str(image), folder=image.parent.name, session=session))
    figures.sort(key=lambda entry: (0 if entry["session"] else 1,
                                    entry["session"] or entry["folder"], entry["path"]))
    return figures


def latest_result_batch(project_root):
    batches = Path(project_root) / "analysis_outputs" / "lotes_transmitancia"
    candidates = [folder for folder in batches.iterdir() if folder.is_dir() and result_figures(folder)] if batches.is_dir() else []
    if not candidates:
        raise FileNotFoundError("No hay lotes con PNG. Active SAVE_PNG y analice las mediciones primero.")
    return max(candidates, key=lambda folder: (folder.stat().st_mtime_ns, folder.name))


def create_result_video(figures, output_root, *, seconds_per_image=2.0, fps=24,
                        size=(1920, 1080), source_label="resultados", progress=print):
    """Write a new MP4 and ordered provenance; pad figures without cropping."""
    if len(figures) < 2:
        raise ValueError("Seleccione al menos dos figuras PNG para crear el video.")
    if not math.isfinite(float(seconds_per_image)) or seconds_per_image <= 0:
        raise ValueError("La duración por imagen debe ser positiva.")
    if not isinstance(fps, int) or not 1 <= fps <= 60:
        raise ValueError("FPS debe ser un entero entre 1 y 60.")
    if len(size) != 2 or any(not isinstance(n, int) or n < 2 or n % 2 for n in size):
        raise ValueError("Ancho y alto deben ser enteros pares positivos.")
    for item in figures:
        if not Path(item["path"]).is_file():
            raise FileNotFoundError(f"No existe la imagen: {item['path']}")
    try:
        import cv2
    except ImportError as error:
        raise ImportError("Para crear MP4 se requiere OpenCV (cv2) en el kernel del notebook.") from error
    frames_per_image = max(1, round(seconds_per_image * fps))
    folder = unique_result_folder(Path(output_root) / "videos", datetime.now().strftime("%Y-%m-%d"))
    target = folder / "zscan_resultados.mp4"
    width, height = size
    writer = cv2.VideoWriter(str(target), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    if not writer.isOpened():
        writer.release()
        raise RuntimeError("OpenCV no pudo abrir el codificador MP4 en este equipo.")
    try:
        for index, item in enumerate(figures, 1):
            progress(f"Imagen {index}/{len(figures)}: {item['folder']}")
            with Image.open(item["path"]) as source:
                source = ImageOps.exif_transpose(source).convert("RGB")
                source = ImageOps.contain(source, (width, height), Image.Resampling.LANCZOS)
                canvas = Image.new("RGB", (width, height), "white")
                canvas.paste(source, ((width-source.width)//2, (height-source.height)//2))
                frame = np.ascontiguousarray(np.asarray(canvas)[:, :, ::-1])
            for _ in range(frames_per_image):
                writer.write(frame)
    finally:
        writer.release()
    capture = cv2.VideoCapture(str(target))
    try:
        valid, _ = capture.read()
        if not capture.isOpened() or not valid:
            raise RuntimeError(f"El MP4 no pudo verificarse: {target}")
    finally:
        capture.release()
    manifest = dict(source_label=source_label, created_at=datetime.now().astimezone().isoformat(),
                    fps=fps, frames_per_image=frames_per_image,
                    seconds_per_image=frames_per_image / fps, width=width, height=height,
                    image_count=len(figures), duration_seconds=len(figures)*frames_per_image/fps,
                    figures=figures, codec="mp4v", video=target.name)
    (folder / "video_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return target, manifest
