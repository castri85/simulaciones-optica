"""Offline reconstruction, numerical equivalence, preservation and partial scans."""
import csv
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from zscan.analysis import NORMALIZATION_POLICY, Roi, aggregate_metrics, analyze, normalize
from zscan.models import CameraSettings
from zscan.post_analysis import (add_relative_axis, analyze_session, export_analysis,
                                 select_session)
from zscan.storage import SessionStore
from zscan.transmittance import (open_measurement, transmittance_rows,
                                 plot_transmittance, export_transmittance,
                                 measurement_catalog, analyze_measurement_range,
                                 export_measurement_range, analyze_measurement_range_live,
                                 centered_roi, configure_closed_aperture, confirm_closed_aperture,
                                 RoiSelectionCancelled, measurement_image_examples, plot_measurement_images)
from zscan.transmittance import measurement_folder_name, unique_result_folder
from zscan.transmittance import select_circular_aperture
from zscan.analysis import CircleRoi, TrackingCircleRoi, maximum_integral_circle


class ImageReanalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="igor_post_test_")
        self.root = Path(self.tmp.name)
        self.roi = Roi(3, 4, 4, 5)
        settings = CameraSettings("TEST", "CS165CU", 24, 20, 10, 50, 0)
        self.settings = settings
        self.dark = np.full((20, 24), 10.5)
        self.reference = np.arange(480, dtype=np.uint16).reshape(20, 24) + 30
        self.ref_metrics = analyze(self.reference, self.dark, self.roi, 10)
        self.store = SessionStore(self.root / "measurements",
                                  dict(camera=asdict(settings), closed_roi=asdict(self.roi),
                                       scan_plan=dict(frames_per_point=2),
                                       normalization_policy=NORMALIZATION_POLICY), save_png=True)
        self.store.save_background(self.dark, settings=settings)
        self.store.save_reference(self.reference, z_commanded=1, z_actual=1,
                                  metrics=self.ref_metrics, settings=settings)
        self.time = datetime(2026, 10, 30, tzinfo=timezone.utc)
        for point in range(2):
            metrics = []
            for index in range(2):
                raw = self.reference + point*4 + index*2
                if point == 1 and index == 0:
                    raw = raw.copy()
                    raw[-1, -1] = 1023
                measurement = analyze(raw, self.dark, self.roi, 10)
                metrics.append(measurement)
                self.store.append_frame(
                    raw, point_index=point, frame_index=index, z_commanded=point+1,
                    z_actual=point+1.001, metrics=measurement,
                    normalized=normalize(measurement, self.ref_metrics),
                    captured_at=self.time+timedelta(seconds=point*4+index),
                )
            mean, oa_std, ca_std = aggregate_metrics(metrics)
            self.store.append_point(point_index=point, z_commanded=point+1,
                                     z_actual=point+1.001, metrics=mean,
                                     normalized=normalize(mean, self.ref_metrics),
                                     frame_count=2, oa_std=oa_std, ca_std=ca_std)
        self.store.finalize("complete")
        self.session = self.store.session_dir

    def tearDown(self):
        plt.close("all")
        self.tmp.cleanup()

    def fingerprint(self):
        return {str(p.relative_to(self.session)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.session.rglob("*") if p.is_file()}

    def test_circular_roi_integrates_only_pixels_inside_circle(self):
        raw = np.arange(25, dtype=np.uint16).reshape(5, 5)
        result = analyze(raw, np.zeros_like(raw, dtype=float), CircleRoi(2, 2, 1), 10)
        self.assertEqual(result.oa, raw.sum())
        self.assertEqual(result.ca, sum(int(raw[y, x]) for x, y in [(2, 2), (1, 2), (3, 2), (2, 1), (2, 3)]))
        with self.assertRaises(ValueError):
            analyze(raw, np.zeros_like(raw), CircleRoi(0, 0, 2), 10)

    def test_renamed_nested_session_resolves_by_name_and_remains_in_catalog(self):
        day = self.root / 'measurements' / '091126'
        day.mkdir()
        renamed = day / 'AuNP_20261109_103612'
        self.session.rename(renamed)
        self.session = renamed
        self.assertEqual(select_session(self.root, renamed.name), renamed.resolve())
        self.assertEqual(select_session(self.root), renamed.resolve())
        self.assertEqual(measurement_catalog(self.root, hardware_only=False)[0]['name'], renamed.name)

    def test_tracking_and_fixed_reference_circle_use_same_oa_reference(self):
        result = open_measurement(self.root, self.session, roi_override=TrackingCircleRoi(2, 2, 2),
                                  compare_fixed_circle=True)
        fixed = CircleRoi(result.roi.x, result.roi.y, result.roi.radius)
        for row in result.frames:
            raw = np.load(self.session / row['source_path'])
            self.assertAlmostEqual(row['ca_fixed'], analyze(raw, self.dark, fixed, 10).ca)
            self.assertGreaterEqual(row['ca'], row['ca_fixed'])
        for row, point in zip(transmittance_rows(result), result.points):
            self.assertAlmostEqual(row['ca_fixed_over_oa_ref'], point['ca_fixed'] / result.reference_metrics.oa)
            self.assertAlmostEqual(row['ca_fixed_over_oa'], point['ca_fixed'] / point['oa'])

    def test_circle_automatic_uses_maximum_integral_and_combined_figure(self):
        circle = select_circular_aperture(self.root, self.session, "automatico", 2,
                                          ask=lambda _: "sí", on_preview=lambda _: None)
        expected, _ = maximum_integral_circle(self.reference, self.dark, 2)
        self.assertEqual((circle.x, circle.y), (expected.x, expected.y))
        self.assertTrue(circle.tracking)
        result = open_measurement(self.root, self.session, roi_override=circle)
        rows = transmittance_rows(result)
        examples = measurement_image_examples(result)
        for frame in result.frames:
            raw = np.load(self.session / frame["source_path"])
            expected_frame, local = maximum_integral_circle(raw, self.dark, 2)
            self.assertEqual((frame["ca_roi_x"], frame["ca_roi_y"]),
                             (expected_frame.x, expected_frame.y))
            self.assertAlmostEqual(frame["ca"], analyze(raw, self.dark, expected_frame, 10).ca)
            self.assertAlmostEqual(frame["ca_centroid_x"], local[0])
        fig = plot_transmittance(result, rows, image_examples=examples)
        self.assertEqual(len(fig.axes), 13)  # Curves, beam sections, shared colorbar.
        self.assertTrue(fig.axes[0].get_shared_x_axes().joined(fig.axes[0], fig.axes[2]))
        self.assertEqual(len([ax for ax in fig.axes if ax.images]), 3)
        for ax, item in zip([a for a in fig.axes if a.images], examples["images"]):
            self.assertEqual(tuple(ax.patches[0].center), (item["roi"]["x"], item["roi"]["y"]))
        output = export_transmittance(result, rows, fig, self.root / "analysis_outputs")
        with (output / "centros_ca_por_imagen.csv").open(encoding="utf-8", newline="") as stream:
            positions = list(csv.DictReader(stream))
        self.assertEqual(len(positions), len(result.frames))
        self.assertAlmostEqual(float(positions[0]["ca_roi_x"]), result.frames[0]["ca_roi_x"])

    def test_automatic_disk_tracks_bright_region_frame_by_frame(self):
        background = np.zeros((25, 25), dtype=float)
        first = np.zeros_like(background)
        second = np.zeros_like(background)
        first[4:9, 4:9] = 10
        second[16:21, 16:21] = 10
        a, centroid_a = maximum_integral_circle(first, background, 2)
        b, centroid_b = maximum_integral_circle(second, background, 2)
        self.assertEqual((a.x, a.y), (6, 6))
        self.assertEqual((b.x, b.y), (18, 18))
        self.assertEqual(centroid_a, (6, 6))
        self.assertEqual(centroid_b, (18, 18))
        self.assertEqual(analyze(first, background, a, 10).ca, 130)
        self.assertEqual(analyze(second, background, b, 10).ca, 130)

    def test_circle_batch_saves_one_composite_png_without_display(self):
        catalog = measurement_catalog(self.root, hardware_only=False)
        circle = CircleRoi(8, 8, 3)
        curves, errors, destination = analyze_measurement_range_live(
            self.root, 1, 1, self.root / "analysis_outputs", catalog=catalog,
            roi_selector=lambda _: circle, show_images=True, save_png=True,
            on_figure=None, progress=lambda _: None)
        self.assertFalse(errors)
        self.assertEqual(curves[0]["analysis_roi"], asdict(circle))
        images = list(destination.glob("*/transmitancia_vs_z.png"))
        self.assertEqual(len(images), 1)
        self.assertFalse(list(destination.rglob("*.pdf")))
        self.assertFalse(list(destination.rglob("*.svg")))
        self.assertTrue(list(destination.glob("*/imagenes_seleccionadas.json")))

    def test_reconstruction_matches_all_online_columns_and_preserves_sources(self):
        before = self.fingerprint()
        result = analyze_session(self.session, circle_radius=3)
        self.assertEqual(len(result.frames), 4)
        self.assertEqual(len(result.points), 2)
        self.assertTrue(all(r["point_complete"] for r in result.points))
        self.assertEqual(sum(r["mismatches"] for r in result.comparison), 0)
        self.assertEqual(result.points[1]["saturated_pixels"], 1)  # Worst frame.
        self.assertEqual(result.frames[1]["elapsed_seconds"], 1)
        self.assertEqual(select_session(self.root).resolve(), self.session.resolve())
        first = export_analysis(result, self.root / "analysis_outputs")
        second = export_analysis(result, self.root / "analysis_outputs")
        self.assertNotEqual(first, second)
        self.assertTrue((first / "analysis.json").exists())
        self.assertEqual(before, self.fingerprint())
        with self.assertRaises(ValueError):
            export_analysis(result, self.session / "analysis_outputs")

    def test_any_folder_selection_and_dynamic_image_position_counts(self):
        before = self.fingerprint()
        for selected in (self.session.name, self.session, self.session / "manifest.json"):
            result = open_measurement(self.root, selected)
            rows = transmittance_rows(result)
            self.assertEqual(len(result.frames), 4)
            self.assertEqual(len(rows), 2)
            self.assertAlmostEqual(rows[0]["ca_over_oa_ref"],
                                   result.points[0]["ca"] / result.reference_metrics.oa)
        fig = plot_transmittance(result, rows)
        self.assertEqual(len(fig.axes), 3)
        np.testing.assert_allclose(fig.axes[2].lines[0].get_ydata(),
                                   [row["ca_counts"] / row["oa_counts"] for row in rows])
        result.manifest["metadata"]["sample"] = "AuNP 1mm"
        destination = export_transmittance(result, rows, fig, self.root / "analysis_outputs", save_png=True)
        self.assertEqual(destination.name, "AuNP 1mm")
        summary = json.loads((destination / "resumen.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["images"], summary["positions"]), (4, 2))
        self.assertTrue((destination / "transmitancia_vs_z.png").is_file())
        self.assertFalse((destination / "transmitancia_vs_z.pdf").exists())
        self.assertFalse((destination / "transmitancia_vs_z.svg").exists())
        from PIL import Image
        with Image.open(destination / "transmitancia_vs_z.png") as image:
            self.assertEqual(image.size, (5750, 4250))
        self.assertEqual(before, self.fingerprint())

    def test_folder_without_reference_has_actionable_error(self):
        path = self.session / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["reference"] = None
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "falta reference"):
            open_measurement(self.root, self.session)

    def test_batch_uses_inclusive_folder_numbers_and_exports_all_curves(self):
        catalog = measurement_catalog(self.root, hardware_only=False)
        self.assertEqual([entry["number"] for entry in catalog], [1])
        curves, errors = analyze_measurement_range(self.root, 1, 1, catalog=catalog,
                                                   progress=lambda _: None)
        self.assertEqual(len(curves), 1)
        self.assertFalse(errors)
        figures, destination = export_measurement_range(curves, errors, self.root / "analysis_outputs")
        self.assertEqual(len(figures), 1)
        self.assertEqual(len(figures[0].axes), 3)
        self.assertEqual(len(list(destination.glob("*/transmitancia_vs_z.png"))), 0)
        self.assertEqual(len(list(destination.glob("*/transmitancia_vs_z.pdf"))), 0)
        with (destination / "todas_las_curvas.csv").open(encoding="utf-8", newline="") as f:
            self.assertEqual(len(list(csv.DictReader(f))), 2)
        with self.assertRaisesRegex(ValueError, "Intervalo inválido"):
            analyze_measurement_range(self.root, 1, 2, catalog=catalog)

    def test_live_batch_displays_each_figure_before_opening_next_folder(self):
        result = analyze_session(self.session)
        first = measurement_catalog(self.root, hardware_only=False)[0]
        catalog = [first, dict(first, number=2)]
        events = []

        def opened(*args, **kwargs):
            events.append("open")
            return result

        def shown(figure):
            self.assertEqual(len(figure.axes), 3)
            events.append("display")

        with patch("zscan.transmittance.open_measurement", side_effect=opened):
            curves, failures, destination = analyze_measurement_range_live(
                self.root, 1, 2, self.root / "analysis_outputs", catalog=catalog,
                on_figure=shown, progress=lambda _: None)
        self.assertEqual(events, ["open", "display", "open", "display"])
        self.assertEqual(len(curves), 2)
        self.assertFalse(failures)
        self.assertEqual(len(list(destination.glob("*/transmitancia_vs_z.csv"))), 2)
        self.assertFalse(list(destination.rglob("*.png")))
        self.assertFalse(list(destination.rglob("*.pdf")))

    def test_interrupt_inside_block_preserves_completed_curves_and_reports_progress(self):
        result = analyze_session(self.session)
        entry = measurement_catalog(self.root, hardware_only=False)[0]
        catalog = [entry, dict(entry, number=2)]
        messages = []
        calls = []
        def opened(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt()
            kwargs["progress"](0, 4)
            kwargs["progress"](1, 4)
            return result
        with patch("zscan.transmittance.open_measurement", side_effect=opened):
            curves, failures, destination = analyze_measurement_range_live(
                self.root, 1, 2, self.root / "analysis_outputs", catalog=catalog,
                progress=messages.append)
        self.assertEqual(len(curves), 1)
        self.assertFalse(failures)
        self.assertTrue(any("imágenes 1/4" in message for message in messages))
        self.assertTrue(any("MEDIDA_INICIAL = 2" in message for message in messages))
        summary = json.loads((destination / "carpetas_y_errores.json").read_text(encoding="utf-8"))
        self.assertTrue(summary["interrupted"])
        self.assertEqual(summary["completed_measurements"], 1)
        with (destination / "todas_las_curvas.csv").open(encoding="utf-8", newline="") as f:
            self.assertEqual(len(list(csv.DictReader(f))), len(result.points))

    def test_interrupt_before_first_folder_returns_readable_empty_summary(self):
        catalog = measurement_catalog(self.root, hardware_only=False)
        with patch("zscan.transmittance.open_measurement", side_effect=KeyboardInterrupt()):
            curves, failures, destination = analyze_measurement_range_live(
                self.root, 1, 1, self.root / "analysis_outputs", catalog=catalog,
                progress=lambda _: None)
        self.assertEqual(curves, [])
        summary = json.loads((destination / "carpetas_y_errores.json").read_text(encoding="utf-8"))
        self.assertTrue(summary["interrupted"])
        self.assertEqual(summary["completed_measurements"], 0)

    def test_notebook_plot_cell_reloads_a_stale_function_without_reanalyzing_images(self):
        import contextlib
        import io
        import zscan.transmittance as module
        result = analyze_session(self.session)
        rows = transmittance_rows(result)
        path = Path(__file__).resolve().parents[1] / "Analizar_cualquier_carpeta_ZScan.ipynb"
        notebook = json.loads(path.read_text(encoding="utf-8"))
        source = next("".join(cell["source"]) for cell in notebook["cells"]
                      if cell["cell_type"] == "code" and
                      "figure = plot_transmittance(" in "".join(cell["source"]))
        namespace = dict(result=result, rows=rows, PROJECT_ROOT=self.root,
                         FIGURE_SIZE_INCHES=(11.5, 8.5), EXPORT_DPI=500, SAVE_PNG=False,
                         SHOW_MEASUREMENT_IMAGES=False,
                         SHOW_FIGURES=False, EXTREMA_INTEGRAL="oa",
                         plot_transmittance=lambda result, rows: None)
        with patch.object(module, "plot_transmittance", lambda result, rows: None):
            with contextlib.redirect_stdout(io.StringIO()):
                exec(compile(source, str(path), "exec"), namespace)
        self.assertEqual(len(namespace["figure"].axes), 3)
        self.assertFalse(list(namespace["output_dir"].rglob("*.png")))

    def test_manual_roi_keeps_center_retries_and_recalculates_ca_only(self):
        before = self.fingerprint()
        replies = iter(["no", "4x4", "sí"])
        previews = []
        selected = confirm_closed_aperture(self.root, self.session,
            dict(mode="manual", size=(6, 6)), ask=lambda _: next(replies),
            on_preview=lambda figure: previews.append(figure))
        self.assertEqual((selected.width, selected.height), (4, 4))
        self.assertEqual(len(previews), 2)
        self.assertLessEqual(abs(selected.x + selected.width / 2 - (self.roi.x + self.roi.width / 2)), 0.5)
        self.assertLessEqual(abs(selected.y + selected.height / 2 - (self.roi.y + self.roi.height / 2)), 0.5)
        result = open_measurement(self.root, self.session, roi_override=selected)
        self.assertEqual(result.reference_metrics.oa, self.ref_metrics.oa)
        self.assertNotEqual(result.reference_metrics.ca, self.ref_metrics.ca)
        self.assertEqual(before, self.fingerprint())
        with self.assertRaises(ValueError):
            centered_roi(self.roi, (100, 100), self.reference.shape)

    def test_manual_roi_cancel_and_opening_mode_choice(self):
        self.assertEqual(configure_closed_aperture(mode="manual", size=(40, 30)),
                         dict(mode="manual", size=(40, 30)))
        self.assertEqual(configure_closed_aperture(mode="guardado"), dict(mode="saved", size=None))
        replies = iter(["manual", "6x6"])
        options = configure_closed_aperture(ask=lambda _: next(replies))
        self.assertEqual(options, dict(mode="manual", size=(6, 6)))
        with self.assertRaisesRegex(ValueError, "cancelada"):
            confirm_closed_aperture(self.root, self.session, options,
                ask=lambda _: "cancelar", on_preview=lambda _: None)
        self.assertIsNone(confirm_closed_aperture(self.root, self.session, dict(mode="saved")))

    def test_reference_and_true_minimum_maximum_images_share_display_scale(self):
        result = analyze_session(self.session)
        examples = measurement_image_examples(result)
        expected = [(str(path.relative_to(self.session)).replace("\\", "/"),
                     float((np.load(path).astype(float) - self.dark).sum()))
                    for path in (self.session / "raw").glob("*.npy")]
        self.assertEqual(examples["images"][1]["path"], min(expected, key=lambda item: item[1])[0])
        self.assertEqual(examples["images"][2]["path"], max(expected, key=lambda item: item[1])[0])
        figure = plot_measurement_images(examples)
        self.assertEqual(len(figure.axes), 10)  # Three beams + six sections + colorbar.
        image_axes = [ax for ax in figure.axes if ax.images]
        limits = [ax.images[0].get_clim() for ax in image_axes]
        self.assertTrue(all(limit == limits[0] for limit in limits))
        self.assertTrue(all(ax.images[0].get_cmap().name == "turbo" for ax in image_axes))
        self.assertTrue(all("pixel_statistics" in item for item in examples["images"]))

    def test_five_folder_block_pauses_before_sixth_and_shows_image_triplets(self):
        result = analyze_session(self.session)
        entry = measurement_catalog(self.root, hardware_only=False)[0]
        catalog = [dict(entry, number=i) for i in range(1, 7)]
        shown, pauses = [], []
        def pause(first, last):
            pauses.append((first, last))
            return False
        with patch("zscan.transmittance.open_measurement", return_value=result) as opened:
            curves, errors, destination = analyze_measurement_range_live(
                self.root, 1, 6, self.root / "analysis_outputs", catalog=catalog,
                on_figure=lambda figure: shown.append(len(figure.axes)),
                progress=lambda _: None, block_size=5, confirm_next_block=pause,
                show_images=True)
        self.assertEqual(opened.call_count, 5)
        self.assertEqual(pauses, [(6, 6)])
        self.assertEqual(len(curves), 5)
        self.assertFalse(errors)
        self.assertEqual(shown, [13] * 5)
        self.assertEqual(len(list(destination.glob("*/imagenes_seleccionadas.json"))), 5)
        names = [curve["output_folder"] for curve in curves]
        self.assertEqual(len(set(names)), 5)
        self.assertEqual(names[1], names[0] + "_02")
        summary = json.loads((destination / "carpetas_y_errores.json").read_text(encoding="utf-8"))
        self.assertEqual([item["output_folder"] for item in summary["measurements"]], names)

    def test_result_names_use_sample_or_measurement_date_and_never_overwrite(self):
        self.assertEqual(measurement_folder_name({"metadata": {"sample": "AuNP 1mm"}}), "AuNP 1mm")
        self.assertEqual(measurement_folder_name({"metadata": {"sample": "AuNP/1:2"}}), "AuNP_1_2")
        self.assertEqual(measurement_folder_name({"metadata": {"sample": "NUL"}}), "muestra_NUL")
        self.assertEqual(measurement_folder_name({"metadata": {"sample": ""},
                                                  "created_at": "2026-11-06T20:10:54+00:00"}), "2026-11-06")
        first = unique_result_folder(self.root / "outputs", "AuNP 1mm")
        (first / "original.txt").write_text("conservar", encoding="utf-8")
        second = unique_result_folder(self.root / "outputs", "AuNP 1mm")
        self.assertEqual(second.name, "AuNP 1mm_02")
        self.assertEqual((first / "original.txt").read_text(encoding="utf-8"), "conservar")

    def test_notebook_batch_reuses_initial_fixed_roi_without_any_roi_question(self):
        import contextlib
        import io
        path = Path(__file__).resolve().parents[1] / "Analizar_cualquier_carpeta_ZScan.ipynb"
        notebook = json.loads(path.read_text(encoding="utf-8"))
        code_cells = ["".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "code"]
        self.assertEqual(sum(source.count(".select_circular_aperture(") for source in code_cells), 1)
        source = next(source for source in code_cells if "def elegir_roi(" in source)
        setup = source.split("curvas, errores, carpeta_lote =", 1)[0].replace(
            "from IPython.display import display\n", "")
        fixed = Roi(2, 3, 4, 4)
        namespace = dict(CA_ROI_FIXED=fixed)
        before = self.fingerprint()
        entry = measurement_catalog(self.root, hardware_only=False)[0]
        catalog = [entry, dict(entry, number=2)]
        with patch("builtins.input", side_effect=AssertionError("ROI question repeated in batch")):
            with contextlib.redirect_stdout(io.StringIO()):
                exec(compile(setup, str(path), "exec"), namespace)
            curves, failures = analyze_measurement_range(self.root, 1, 2, catalog=catalog,
                roi_selector=namespace["elegir_roi"], progress=lambda _: None)
        self.assertFalse(failures)
        self.assertEqual(len(curves), 2)
        self.assertTrue(all(curve["analysis_roi"] == asdict(fixed) for curve in curves))
        self.assertEqual(before, self.fingerprint())

    def test_older_session_keeps_files_and_skips_incompatible_ca_comparison(self):
        manifest_path = self.session / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["metadata"].pop("normalization_policy")
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        before = self.fingerprint()
        result = analyze_session(self.session)
        self.assertTrue(any("predates or lacks" in issue for issue in result.issues))
        self.assertFalse(any(row["field"] in {"t_ca", "ratio"} for row in result.comparison))
        self.assertEqual(before, self.fingerprint())

    def test_missing_image_is_explicit_or_png_fallback_remains_numerically_equal(self):
        image = next((self.session / "raw").glob("*.npy"))
        image.unlink()
        with self.assertRaises(FileNotFoundError):
            analyze_session(self.session)
        fallback = analyze_session(self.session, allow_png_fallback=True)
        self.assertEqual(len(fallback.frames), 4)
        self.assertEqual(sum(r["used_png"] for r in fallback.frames), 1)
        self.assertEqual(sum(r["mismatches"] for r in fallback.comparison), 0)
        partial = analyze_session(self.session, skip_missing_images=True)
        self.assertEqual(len(partial.frames), 3)
        self.assertEqual(len(partial.skipped_frames), 1)
        self.assertEqual(sum(not p["point_complete"] for p in partial.points), 1)

    def test_saved_partial_group_is_retained_without_inventing_completed_point(self):
        rows = (self.session / "points.csv").read_text().splitlines()
        (self.session / "points.csv").write_text("\n".join(rows[:2])+"\n")
        result = analyze_session(self.session)
        self.assertEqual(len(result.points), 2)
        self.assertTrue(result.points[0]["point_complete"])
        self.assertFalse(result.points[1]["point_complete"])

    def test_exploratory_roi_does_not_change_acquisition_or_compare_wrong_ca(self):
        before = self.fingerprint()
        result = analyze_session(self.session, roi_override=Roi(0, 0, 2, 2), circle_radius=2)
        self.assertFalse(result.comparison)
        self.assertNotEqual(result.reference_metrics.ca, self.ref_metrics.ca)
        self.assertTrue(all(np.isfinite(r["circle_sum"]) for r in result.frames))
        self.assertEqual(before, self.fingerprint())

    def test_incompatible_background_settings_are_rejected(self):
        path = self.session / "manifest.json"
        doc = json.loads(path.read_text())
        doc["background"]["settings"]["exposure_ms"] = 123
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "Incompatible background"):
            analyze_session(self.session)

    def test_relative_axes_use_fixed_initial_window_and_handle_zero_baseline(self):
        fig, ax = plt.subplots()
        self.assertIsNone(add_relative_axis(ax, [1, 2], sample_count=20))
        self.assertIsNotNone(add_relative_axis(ax, np.zeros(20), sample_count=20))
        self.assertIsNotNone(add_relative_axis(ax, np.ones(20), sample_count=20))


if __name__ == "__main__":
    unittest.main()
