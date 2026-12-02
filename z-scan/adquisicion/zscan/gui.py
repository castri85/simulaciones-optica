"""Tkinter interface for the one-camera, two-region Z-scan workflow."""

from __future__ import annotations

import math
import shutil
import threading
import tkinter as tk
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from queue import Empty, Queue
from tkinter import filedialog, messagebox, ttk
from typing import Callable

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from PIL import Image, ImageDraw, ImageTk

from .analysis import NORMALIZATION_POLICY, Roi, analyze, raw_saturation
from .camera import (SimulatedCamera, ThorlabsCamera,
                     discover_thorlabs_cameras)
from .models import CameraControls, CameraSettings, Frame, StageStatus
from .version import APP_VERSION
from .preferences import load_preferences, save_preferences
from .instance import SingleInstance
from .runtime import validate_runtime
from .stage import SimulatedStage, XaLinearStage, discover_xa_stages
from .apt import (Tdc001Stage, discover_tdc001_stages, AptCleanupError, TDC_BACKEND,
                  XA_BACKEND, DEFAULT_TDC_SERIAL)
from .storage import SessionStore
from .workflow import (MeasurementWorkflow, PointResult, ScanPlan, ScanStopped,
                       observed_extrema)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _OperationAborted(RuntimeError):
    """A queued call belongs to a connection that already failed."""


class ZScanApp(tk.Tk):
    def __init__(self, *, preferences_path: Path | None = None) -> None:
        super().__init__()
        self.title(f"Igor Z-scan v{APP_VERSION} · CS165CU + MTS50-Z8")
        self.geometry("1450x920")
        self.minsize(1180, 760)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zscan")
        self.events: Queue[tuple] = Queue()
        self.busy: str | None = None
        self.camera: SimulatedCamera | ThorlabsCamera | None = None
        self.stage: SimulatedStage | XaLinearStage | Tdc001Stage | None = None
        self.camera_settings: CameraSettings | None = None
        self.stage_status: StageStatus | None = None
        self.store: SessionStore | None = None
        self.workflow: MeasurementWorkflow | None = None
        self.scan_active = False
        self.session_finished = False
        self.home_required = False
        self.stop_event = threading.Event()
        self.emergency_event = threading.Event()
        self._closing = False
        self._fault_event = threading.Event()
        self._connection_epoch = 0
        self._stage_poll_pending = False
        self._must_restart = False
        self._preferences_path = preferences_path
        self._preferences = load_preferences(preferences_path)
        self._preview_image: ImageTk.PhotoImage | None = None
        self._points: list[PointResult] = []
        # Preview never owns `busy`: video must not flicker/disable preparation buttons.
        self._preview_pending = False
        self._latest_frame: Frame | None = None
        self._background_image: np.ndarray | None = None
        self._reference_frame: Frame | None = None
        self._image_photos: dict[tk.Canvas, ImageTk.PhotoImage] = {}
        self._image_geometry: dict[tk.Canvas, tuple[int, int, int, int]] = {}
        self._thumb_photos: dict[str, ImageTk.PhotoImage] = {}
        self._gain_supported = True

        self.backend_var = tk.StringVar(value="Simulation")
        self.controller_var = tk.StringVar(value=self._preferences.get("stage_backend", TDC_BACKEND))
        self.camera_serial_var = tk.StringVar(value="SIM-CS165CU-001")
        self.stage_serial_var = tk.StringVar(value="SIM-KDC101-001")
        self.exposure_var = tk.StringVar(value="50")
        self.gain_var = tk.StringVar(value="0")
        self.preview_var = tk.BooleanVar(value=False)
        self.save_png_var = tk.BooleanVar(value=self._preferences.get("save_png", "false").lower() == "true")
        self.output_var = tk.StringVar(value=str(PROJECT_ROOT / "measurements"))
        self.sample_var = tk.StringVar(value="sample")
        self.wavelength_var = tk.StringVar()
        self.dark_count_var = tk.StringVar(value="20")
        self.reference_z_var = tk.StringVar(value="1.0")
        self.roi_x_var = tk.StringVar(value="532")
        self.roi_y_var = tk.StringVar(value="716")
        self.roi_w_var = tk.StringVar(value="10")
        self.roi_h_var = tk.StringVar(value="10")
        self.start_var = tk.StringVar(value="1.0")
        self.stop_var = tk.StringVar(value="49.0")
        self.points_var = tk.StringVar(value="80")
        self.frames_var = tk.StringVar(value="5")
        self.settle_var = tk.StringVar(value="0.5")
        self.status_var = tk.StringVar(value="Select the devices and connect.")
        self.camera_status_var = tk.StringVar(value="Camera: disconnected")
        self.stage_status_var = tk.StringVar(value="Stage: disconnected")
        self.stage_detail_var = tk.StringVar(value="Stage: disconnected")
        self.dark_status_var = tk.StringVar(value="Background: pending")
        self.reference_status_var = tk.StringVar(value="Reference: pending")
        self.live_metrics_var = tk.StringVar(value="No images")
        self.saturation_var = tk.StringVar(value="Saturation: no camera image")
        self.progress_var = tk.StringVar(value="0 / 0 positions")

        self.theme_var = tk.StringVar(value="Dark")
        self.image_source_var = tk.StringVar(value="Camera")
        self.autoscale_var = tk.BooleanVar(value=False)
        self.reference_move_var = tk.BooleanVar(value=False)
        self.move_z_var = tk.StringVar(value="1.0")
        self.jog_step_var = tk.StringVar(value="0.1")
        self.position_var = tk.StringVar(value="Current Z: not read")
        self.camera_range_var = tk.StringVar(value="Connect the camera to read its supported ranges.")
        self.reference_hint_var = tk.StringVar()
        self.image_detail_var = tk.StringVar(value="Connect the devices and start the camera view.")
        self.background_detail_var = tk.StringVar(value="No background")
        self.reference_detail_var = tk.StringVar(value="No reference")
        self._build_ui()
        self._apply_theme()
        remembered_mode = self._preferences.get("backend", "Simulation")
        self.backend_var.set(remembered_mode)
        self._backend_changed()
        if remembered_mode == "Hardware" and self.camera_serial_var.get():
            self._log("Last connected devices restored. Connect devices to verify them; search is optional.")
        self._update_controls()
        self.after(50, self._poll_events)
        self.after(350, self._preview_tick)
        self.after(750, self._stage_status_tick)

    @staticmethod
    def _field(parent: ttk.Widget, label: str, variable: tk.Variable,
               row: int, column: int, width: int = 11) -> ttk.Entry:
        ttk.Label(parent, text=label).grid(row=row, column=column, sticky="w", padx=5, pady=(6, 0))
        entry = ttk.Entry(parent, textvariable=variable, width=width)
        entry.grid(row=row + 1, column=column, sticky="ew", padx=5, pady=(0, 4))
        return entry

    def _build_ui(self) -> None:
        shell = ttk.Frame(self, padding=10)
        shell.pack(fill="both", expand=True)
        header = ttk.Frame(shell)
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text=f"Igor Z-scan · v{APP_VERSION}",
                  font=("Segoe UI", 18, "bold")).pack(side="left")
        theme = ttk.Combobox(header, textvariable=self.theme_var,
                             values=("Dark", "Light"), state="readonly", width=10)
        theme.pack(side="right")
        theme.bind("<<ComboboxSelected>>", self._apply_theme)
        hardware = ttk.LabelFrame(shell, text="Devices · CS165CU camera / MTS50-Z8 stage", padding=10)
        hardware.pack(fill="x")
        for col in range(6):
            hardware.columnconfigure(col, weight=1, uniform="devices")
        ttk.Label(hardware, text="Mode").grid(row=0, column=0, sticky="w")
        ttk.Label(hardware, text="Camera · serial").grid(row=0, column=1, sticky="w")
        ttk.Label(hardware, text="Motor controller · serial").grid(row=0, column=2, sticky="w")
        self.backend_combo = ttk.Combobox(hardware, textvariable=self.backend_var,
                                         values=("Simulation", "Hardware"), state="readonly", width=12)
        self.backend_combo.grid(row=1, column=0, sticky="ew", padx=(0, 6))
        self.backend_combo.bind("<<ComboboxSelected>>", lambda _e: self._backend_changed())
        self.camera_combo = ttk.Combobox(hardware, textvariable=self.camera_serial_var, width=15)
        self.camera_combo.grid(row=1, column=1, sticky="ew", padx=6)
        self.stage_combo = ttk.Combobox(hardware, textvariable=self.stage_serial_var, width=15)
        self.stage_combo.grid(row=1, column=2, sticky="ew", padx=6)
        # A separate row preserves usable button widths at the minimum window size.
        self.controller_combo = ttk.Combobox(hardware, textvariable=self.controller_var,
                                             values=(TDC_BACKEND, XA_BACKEND),
                                             state="readonly", width=18)
        self.controller_combo.grid(row=2, column=2, sticky="ew", padx=6, pady=(5, 0))
        self.controller_combo.bind("<<ComboboxSelected>>", lambda _e: self._controller_changed())
        self.refresh_button = ttk.Button(hardware, text="Search devices", command=self._refresh_devices,
                                         style="Connect.TButton")
        self.connect_button = ttk.Button(hardware, text="Connect devices", command=self._connect,
                                         style="Start.TButton")
        self.disconnect_button = ttk.Button(hardware, text="Disconnect", command=self._disconnect,
                                            style="Stop.TButton")
        for col, button in enumerate((self.refresh_button, self.connect_button, self.disconnect_button), 3):
            button.grid(row=1, column=col, sticky="ew", padx=6)
        ttk.Label(hardware, textvariable=self.camera_status_var).grid(row=3, column=0, columnspan=3,
                                                                     sticky="w", pady=(8, 0))
        ttk.Label(hardware, textvariable=self.stage_status_var).grid(row=3, column=3, columnspan=3,
                                                                    sticky="w", pady=(8, 0))
        # Persistent on every tab; warning text never opens a dialog or stops motion.
        self.saturation_label = ttk.Label(
            shell, textvariable=self.saturation_var, style="Saturation.Wait.TLabel",
            padding=(8, 5), anchor="w",
        )
        self.saturation_label.pack(fill="x", pady=(6, 0))
        self.tabs = ttk.Notebook(shell)
        self.prep_tab = ttk.Frame(self.tabs, padding=8)
        self.scan_tab = ttk.Frame(self.tabs, padding=8)
        self.image_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.prep_tab, text="1. Settings and camera")
        self.tabs.add(self.scan_tab, text="2. Scan and results")
        self.tabs.add(self.image_tab, text="3. Full-size image")
        self._build_preparation()
        self._build_scan()
        self._build_image()
        self.tabs.bind("<<NotebookTabChanged>>", lambda _e: self.after_idle(self._draw_views))
        footer = ttk.Frame(shell)
        # Reserve status space before packing the expanding notebook; otherwise
        # the hidden full-size image/plot pages can push the footer off-screen.
        footer.pack(side="bottom", fill="x")
        ttk.Label(footer, textvariable=self.status_var, wraplength=1050).pack(side="left", fill="x", expand=True)
        ttk.Label(footer, textvariable=self.progress_var).pack(side="right")
        self.tabs.pack(fill="both", expand=True, pady=(10, 6))

    def _apply_theme(self, _event=None) -> None:
        # Same palette, typography and action colours as the SPR reference UI.
        dark = self.theme_var.get() == "Dark"
        p = dict(background="#08111f", panel="#132238", plot="#020916", foreground="#f8fafc",
                 muted="#b9c7da", grid="#36506f") if dark else dict(
                 background="#eef3f8", panel="#ffffff", plot="#ffffff", foreground="#0f172a",
                 muted="#475569", grid="#a9bed3")
        self.palette = p
        self.configure(background=p["background"])
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10))
        for name in ("TFrame", "TLabelframe", "TNotebook"):
            style.configure(name, background=p["background"], bordercolor=p["grid"])
        for name in ("TLabel", "TLabelframe.Label", "TCheckbutton", "TRadiobutton"):
            style.configure(name, background=p["background"], foreground=p["foreground"])
        style.configure("TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        style.configure("Saturation.Alert.TLabel", background="#b91c1c", foreground="white",
                        font=("Segoe UI", 10, "bold"))
        style.configure("Saturation.Clear.TLabel", background=p["background"],
                        foreground=p["foreground"], font=("Segoe UI", 10))
        style.configure("Saturation.Wait.TLabel", background=p["background"],
                        foreground=p["muted"], font=("Segoe UI", 10))
        style.configure("SaturatedImage.TLabel", background=p["background"],
                        foreground="#fca5a5" if dark else "#b91c1c",
                        font=("Segoe UI", 10, "bold"))
        style.configure("TNotebook.Tab", background=p["panel"], foreground=p["foreground"], padding=(15, 10))
        style.map("TNotebook.Tab", background=[("selected", "#2563eb")], foreground=[("selected", "white")])
        style.configure("TButton", background=p["panel"], foreground=p["foreground"],
                        padding=(10, 9), font=("Segoe UI", 10, "bold"))
        style.map("TButton", foreground=[("disabled", p["muted"])])
        for name, color, hover in (("Connect", "#0e7490", "#0891b2"), ("Start", "#15803d", "#16a34a"),
                                   ("Stop", "#b91c1c", "#dc2626"), ("Snapshot", "#7e22ce", "#9333ea")):
            style.configure(name + ".TButton", background=color, foreground="white", bordercolor=color)
            style.map(name + ".TButton", background=[("disabled", p["panel"]), ("active", hover)],
                      foreground=[("disabled", p["muted"]), ("!disabled", "white")])
        for name in ("TEntry", "TCombobox", "TSpinbox"):
            style.configure(name, fieldbackground=p["plot"], foreground=p["foreground"],
                            background=p["panel"], insertcolor=p["foreground"], arrowcolor=p["foreground"])
            style.map(name, foreground=[("disabled", p["muted"])], fieldbackground=[("readonly", p["plot"])])
        for canvas in self.image_canvases:
            canvas.configure(background=p["plot"])
        for canvas in self._settings_scroll_canvases:
            canvas.configure(background=p["background"])
        for thumb in (self.background_thumb, self.reference_thumb):
            thumb.configure(background=p["plot"], foreground=p["muted"])
        self.log.configure(background=p["plot"], foreground=p["foreground"], insertbackground=p["foreground"])
        self._draw_views()
        self._redraw_plots()

    def _action_row(self, parent, buttons) -> None:
        for col, button in enumerate(buttons):
            parent.columnconfigure(col, weight=1, uniform="actions")
            button.grid(row=0, column=col, sticky="ew", padx=4, pady=4)

    def _build_preparation(self) -> None:
        # Resizable settings/image split keeps the beam visible while editing controls.
        split = ttk.Panedwindow(self.prep_tab, orient="horizontal")
        split.pack(fill="both", expand=True)
        controls = ttk.Frame(split, width=510)
        monitor = ttk.Frame(split)
        split.add(controls, weight=4)
        split.add(monitor, weight=6)
        settings = ttk.Notebook(controls)
        settings.pack(fill="both", expand=True, padx=(0, 8))
        # Scroll each group vertically on smaller screens instead of hiding lower controls.
        self._settings_scroll_canvases = []
        camera_page = self._settings_page(settings, "Camera / stage")
        calibration_page = self._settings_page(settings, "Background / reference")
        session_page = self._settings_page(settings, "Session / ROI")
        self.settings_tabs = settings
        self.calibration_page = calibration_page
        camera = ttk.LabelFrame(camera_page, text="Camera controls", padding=10)
        camera.pack(fill="x")
        for col in range(2):
            camera.columnconfigure(col, weight=1)
        ttk.Label(camera, text="Exposure (ms)").grid(row=0, column=0, sticky="w")
        ttk.Label(camera, text="Gain (dB)").grid(row=0, column=1, sticky="w")
        self.exposure_entry = ttk.Spinbox(camera, textvariable=self.exposure_var,
                                          from_=0.001, to=100000, increment=0.1, width=12)
        self.gain_entry = ttk.Spinbox(camera, textvariable=self.gain_var, from_=0, to=24, increment=0.1, width=12)
        self.exposure_entry.grid(row=1, column=0, sticky="ew", padx=(0, 5), pady=5)
        self.gain_entry.grid(row=1, column=1, sticky="ew", padx=(5, 0), pady=5)
        self.read_camera_button = ttk.Button(camera, text="Read from camera", command=self._read_camera_controls,
                                             style="Connect.TButton")
        self.apply_camera_button = ttk.Button(camera, text="Apply settings", command=self._apply_camera,
                                              style="Start.TButton")
        self.read_camera_button.grid(row=2, column=0, sticky="ew", padx=(0, 5), pady=5)
        self.apply_camera_button.grid(row=2, column=1, sticky="ew", padx=(5, 0), pady=5)
        ttk.Label(camera, textvariable=self.camera_range_var, wraplength=420).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=5)
        ttk.Label(camera, text="Changing exposure or gain requires a new background.",
                  wraplength=420).grid(row=4, column=0, columnspan=2, sticky="w")
        stage = ttk.LabelFrame(camera_page, text="Manual movement · mm", padding=10)
        stage.pack(fill="x", pady=(10, 0))
        ttk.Label(stage, textvariable=self.position_var, font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=4)
        ttk.Label(stage, textvariable=self.stage_detail_var, wraplength=420).pack(anchor="w", pady=4)
        fields = ttk.Frame(stage)
        fields.pack(fill="x")
        fields.columnconfigure(0, weight=1)
        fields.columnconfigure(1, weight=1)
        self.move_entry = self._field(fields, "Target Z (mm)", self.move_z_var, 0, 0)
        self.jog_entry = self._field(fields, "Jog step (mm)", self.jog_step_var, 0, 1)
        move = ttk.Frame(stage)
        move.pack(fill="x")
        self.jog_minus_button = ttk.Button(move, text="− Jog", command=lambda: self._jog(-1))
        self.move_button = ttk.Button(move, text="Move to Z", command=self._move_stage, style="Start.TButton")
        self.jog_plus_button = ttk.Button(move, text="+ Jog", command=lambda: self._jog(1))
        self._action_row(move, (self.jog_minus_button, self.move_button, self.jog_plus_button))
        actions = ttk.Frame(stage)
        actions.pack(fill="x", pady=(5, 0))
        self.position_button = ttk.Button(actions, text="Read position", command=self._read_position)
        self.home_button = ttk.Button(actions, text="Home stage", command=self._home, style="Connect.TButton")
        self.stop_stage_button = ttk.Button(actions, text="STOP", command=self._emergency_stop, style="Stop.TButton")
        self._action_row(actions, (self.position_button, self.home_button, self.stop_stage_button))
        ttk.Label(stage, text="Homing is required for movement. Capturing a reference here does not move the stage.",
                  wraplength=420).pack(anchor="w", pady=(8, 0))

        dark = ttk.LabelFrame(calibration_page, text="1 · Background", padding=10)
        dark.pack(fill="x")
        dark.columnconfigure(0, weight=1)
        dark.columnconfigure(1, weight=2)
        self.dark_count_entry = self._field(dark, "Dark frames", self.dark_count_var, 0, 0)
        self.dark_button = ttk.Button(dark, text="Capture background", command=self._capture_background,
                                      style="Connect.TButton")
        self.dark_button.grid(row=1, column=1, sticky="ew", padx=5, pady=4)
        ttk.Label(dark, textvariable=self.dark_status_var, wraplength=420).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Label(dark, text="Block the light before capturing. The median image will appear on the right.",
                  wraplength=420).grid(row=3, column=0, columnspan=2, sticky="w")
        reference = ttk.LabelFrame(calibration_page, text="2 · Illuminated reference", padding=10)
        reference.pack(fill="x", pady=(10, 0))
        reference.columnconfigure(0, weight=1)
        self.reference_move_check = ttk.Checkbutton(reference, text="Move to a Z before capturing",
                                                     variable=self.reference_move_var, command=self._update_controls)
        self.reference_move_check.grid(row=0, column=0, sticky="w", pady=4)
        self.reference_z_entry = self._field(reference, "Target Z (mm) · optional", self.reference_z_var, 1, 0)
        self.reference_z_label = reference.grid_slaves(row=1, column=0)[0]
        self.reference_button = ttk.Button(reference, text="Capture reference here", command=self._capture_reference,
                                           style="Snapshot.TButton")
        self.reference_button.grid(row=3, column=0, sticky="ew", pady=8)
        ttk.Label(reference, textvariable=self.reference_status_var, wraplength=420).grid(row=4, column=0, sticky="w")
        ttk.Label(reference, textvariable=self.reference_hint_var, wraplength=420,
                  font=("Segoe UI", 10, "bold")).grid(row=5, column=0, sticky="w", pady=8)
        ttk.Label(reference, text="Restore the light. You can retake this capture; earlier images remain in their folders.",
                  wraplength=420).grid(row=6, column=0, sticky="w")

        session = ttk.LabelFrame(session_page, text="Session details", padding=10)
        session.pack(fill="x")
        session.columnconfigure(0, weight=1)
        session.columnconfigure(1, weight=1)
        ttk.Label(session, text="Output folder").grid(row=0, column=0, columnspan=2, sticky="w")
        self.output_entry = ttk.Entry(session, textvariable=self.output_var)
        self.output_entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=5)
        ttk.Button(session, text="Choose folder…", command=self._choose_output).grid(row=2, column=0, columnspan=2, sticky="ew")
        self.sample_entry = self._field(session, "Sample / run", self.sample_var, 3, 0)
        self.wavelength_entry = self._field(session, "Wavelength (nm) · optional", self.wavelength_var, 3, 1)
        self.new_session_button = ttk.Button(session, text="New session", command=self._new_session)
        self.new_session_button.grid(row=5, column=0, columnspan=2, sticky="ew", pady=6)
        self.png_export_check = ttk.Checkbutton(
            session, text="Also save 16-bit PNG copies for viewing (uses extra storage)",
            variable=self.save_png_var, command=self._save_png_preference)
        self.png_export_check.grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(session, text="Raw .npy files are always saved for analysis; PNG copies include the background, reference and scan frames.",
                  wraplength=440).grid(row=7, column=0, columnspan=2, sticky="w", pady=(2, 4))
        analysis = ttk.LabelFrame(session_page, text="Closed aperture · fixed ROI", padding=10)
        analysis.pack(fill="x", pady=(10, 0))
        for col in range(2):
            analysis.columnconfigure(col, weight=1)
        self.roi_entries = [self._field(analysis, "Start X (px)", self.roi_x_var, 0, 0),
                            self._field(analysis, "Start Y (px)", self.roi_y_var, 0, 1),
                            self._field(analysis, "Width (px)", self.roi_w_var, 2, 0),
                            self._field(analysis, "Height (px)", self.roi_h_var, 2, 1)]
        self.apply_roi_button = ttk.Button(analysis, text="Apply ROI / retake reference", command=self._apply_roi)
        self.apply_roi_button.grid(row=4, column=0, columnspan=2, sticky="ew", pady=7)
        ttk.Label(analysis, text="Click the image to centre the ROI. OA sums the entire frame.",
                  wraplength=420).grid(row=5, column=0, columnspan=2, sticky="w")

        monitor.columnconfigure(0, weight=1)
        monitor.rowconfigure(2, weight=1)
        video = ttk.Frame(monitor)
        video.grid(row=0, column=0, sticky="ew")
        self.preview_button = ttk.Button(video, text="Start video", command=self._start_preview, style="Start.TButton")
        self.pause_preview_button = ttk.Button(video, text="Pause video", command=self._stop_preview, style="Stop.TButton")
        self.snapshot_button = ttk.Button(video, text="Capture image", command=self._snapshot, style="Snapshot.TButton")
        self._action_row(video, (self.preview_button, self.pause_preview_button, self.snapshot_button))
        sources = ttk.Frame(monitor)
        sources.grid(row=1, column=0, sticky="ew", pady=5)
        ttk.Label(sources, text="Show:").pack(side="left")
        source = ttk.Combobox(sources, textvariable=self.image_source_var,
                              values=("Camera", "Background", "Reference", "Reference − background"),
                              state="readonly", width=25)
        source.pack(side="left", padx=6)
        source.bind("<<ComboboxSelected>>", lambda _e: self._draw_views())
        ttk.Checkbutton(sources, text="Auto display scale", variable=self.autoscale_var,
                         command=self._draw_views).pack(side="left")
        self.image_canvas = tk.Canvas(monitor, width=650, height=350, background="#020916", highlightthickness=0,
                                      cursor="crosshair")
        self.image_canvas.grid(row=2, column=0, sticky="nsew")
        self.image_canvas.bind("<Configure>", lambda _e: self._draw_views())
        self.image_canvas.bind("<Button-1>", self._image_roi_click)
        self.image_detail_label = ttk.Label(monitor, textvariable=self.image_detail_var, wraplength=760)
        self.image_detail_label.grid(row=3, column=0, sticky="ew", pady=5)
        gallery = ttk.Frame(monitor)
        gallery.grid(row=4, column=0, sticky="ew")
        for col in range(2):
            gallery.columnconfigure(col, weight=1, uniform="gallery")
        dark_card = ttk.LabelFrame(gallery, text="Saved background", padding=5)
        reference_card = ttk.LabelFrame(gallery, text="Saved reference", padding=5)
        dark_card.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        reference_card.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.background_thumb = tk.Label(dark_card, text="No background", background="#020916")
        self.reference_thumb = tk.Label(reference_card, text="No reference", background="#020916")
        for thumb in (self.background_thumb, self.reference_thumb):
            thumb.pack(fill="x")
        self.background_thumb.bind("<Button-1>", lambda _e: self._select_source("Background"))
        self.reference_thumb.bind("<Button-1>", lambda _e: self._select_source("Reference"))
        ttk.Label(dark_card, textvariable=self.background_detail_var, wraplength=240).pack(fill="x", pady=3)
        ttk.Label(reference_card, textvariable=self.reference_detail_var, wraplength=240).pack(fill="x", pady=3)
        self.image_canvases = [self.image_canvas]
        self.bind("<MouseWheel>", self._scroll_settings)

    def _settings_page(self, notebook: ttk.Notebook, title: str) -> ttk.Frame:
        """Return a settings body whose controls remain reachable at minimum window size."""
        page = ttk.Frame(notebook)
        notebook.add(page, text=title)
        canvas = tk.Canvas(page, width=500, height=450, highlightthickness=0)
        scrollbar = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(canvas, padding=8)
        window = canvas.create_window(0, 0, window=body, anchor="nw")
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        self._settings_scroll_canvases.append(canvas)
        return body

    def _scroll_settings(self, event) -> None:
        """Scroll only the settings pane; preserve native spinbox/combobox wheel input."""
        if event.widget.winfo_class() in {"TSpinbox", "TCombobox"}:
            return
        for canvas in self._settings_scroll_canvases:
            if (canvas.winfo_ismapped() and canvas.winfo_rootx() <= event.x_root < canvas.winfo_rootx() + canvas.winfo_width()
                    and canvas.winfo_rooty() <= event.y_root < canvas.winfo_rooty() + canvas.winfo_height()):
                canvas.yview_scroll(-int(event.delta / 120), "units")
                break

    def _build_scan(self) -> None:
        tab = self.scan_tab
        plan = ttk.LabelFrame(tab, text="Scan plan", padding=8)
        plan.pack(fill="x")
        self.start_entry = self._field(plan, "Start Z (mm)", self.start_var, 0, 0)
        self.stop_entry = self._field(plan, "End Z (mm)", self.stop_var, 0, 1)
        self.points_entry = self._field(plan, "Positions", self.points_var, 0, 2)
        self.frames_entry = self._field(plan, "Frames / Z", self.frames_var, 0, 3)
        self.settle_entry = self._field(plan, "Settling time (s)", self.settle_var, 0, 4)
        self.plan_entries = (self.start_entry, self.stop_entry, self.points_entry,
                             self.frames_entry, self.settle_entry)
        self.start_button = ttk.Button(plan, text="Start measurement", command=self._start_scan, style="Start.TButton")
        self.start_button.grid(row=2, column=0, columnspan=2, sticky="ew", padx=5, pady=8)
        self.stop_button = ttk.Button(plan, text="Stop", command=self._stop_scan)
        self.stop_button.grid(row=2, column=2, sticky="ew", padx=5, pady=8)
        self.emergency_button = ttk.Button(plan, text="EMERGENCY STOP", command=self._emergency_stop, style="Stop.TButton")
        self.emergency_button.grid(row=2, column=3, columnspan=2, sticky="ew", padx=5, pady=8)
        for column in range(5):
            plan.columnconfigure(column, weight=1)

        ttk.Label(plan, text="Saturation: visual warning only; measurement continues.").grid(
            row=3, column=0, columnspan=5, sticky="w", pady=3)
        self.figure = Figure(figsize=(11, 6), dpi=100, constrained_layout=True)
        self.ax_norm = self.figure.add_subplot(221)
        self.ax_ca = self.ax_norm.twinx()
        self.ax_ratio = self.figure.add_subplot(222)
        self.ax_centroid = self.figure.add_subplot(223)
        self.ax_saturation = self.figure.add_subplot(224)
        self.plot_canvas = FigureCanvasTkAgg(self.figure, master=tab)
        self.plot_canvas.get_tk_widget().pack(fill="both", expand=True, pady=5)
        self._redraw_plots()

        bottom = ttk.Frame(tab)
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.live_metrics_var).pack(side="left", fill="x", expand=True)
        self.log = tk.Text(tab, height=5, wrap="word", state="disabled")
        self.log.pack(fill="x", pady=(5, 0))

    def _build_image(self) -> None:
        ttk.Label(self.image_tab, text="Image selected in Settings · shared display scale and ROI. Files retain raw sensor pixels.").pack(anchor="w")
        canvas = tk.Canvas(self.image_tab, width=900, height=600, background="#020916", highlightthickness=0,
                           cursor="crosshair")
        canvas.pack(fill="both", expand=True, pady=8)
        canvas.bind("<Configure>", lambda _e: self._draw_views())
        canvas.bind("<Button-1>", self._image_roi_click)
        self.image_canvases.append(canvas)
        self.full_image_detail_label = ttk.Label(
            self.image_tab, textvariable=self.image_detail_var, wraplength=1100)
        self.full_image_detail_label.pack(anchor="w")

    def _backend_changed(self) -> None:
        if self.camera is not None:
            return
        if self.backend_var.get() == "Simulation":
            camera, stage = "SIM-CS165CU-001", self._simulated_stage_serial()
        else:
            camera = self._preferences.get("camera_serial", "")
            stage = self._preferred_stage_serial()
        self.camera_serial_var.set(camera)
        self.stage_serial_var.set(stage)
        self.camera_combo.configure(values=(camera,) if camera else ())
        self.stage_combo.configure(values=(stage,) if stage else ())
        self._update_controls()

    def _preferred_stage_serial(self) -> str:
        saved = self._preferences.get("stage_serial", "")
        if self.controller_var.get() == TDC_BACKEND:
            return saved if saved.startswith("83") else DEFAULT_TDC_SERIAL
        return saved if saved.startswith("27") else ""

    def _simulated_stage_serial(self) -> str:
        model = "TDC001" if self.controller_var.get() == TDC_BACKEND else "KDC101"
        return f"SIM-{model}-001"

    def _controller_changed(self) -> None:
        if self.camera is not None or self.stage is not None:
            return
        self._backend_changed()

    def _choose_output(self) -> None:
        chosen = filedialog.askdirectory(parent=self, initialdir=self.output_var.get())
        if chosen:
            self.output_var.set(chosen)

    def _save_png_preference(self) -> None:
        """Remember the optional PNG export setting for the next session."""
        self._preferences["save_png"] = "true" if self.save_png_var.get() else "false"
        try:
            save_preferences(self._preferences, self._preferences_path)
        except OSError as exc:
            self._log(f"PNG export preference could not be saved: {exc}")
        self._update_controls()

    def _log(self, message: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        self.status_var.set(message)

    def _submit(self, name: str, function: Callable[[], object],
                done: Callable[[object], None]) -> None:
        if self.busy is not None or self._closing or self._fault_event.is_set():
            return
        self.busy = name
        self._update_controls()
        epoch = self._connection_epoch
        future = self.executor.submit(self._run_operation, function, epoch)

        def completed(task: Future[object]) -> None:
            try:
                result = task.result()
            except _OperationAborted:
                return
            except Exception as exc:
                self.events.put(("error", (name, exc), epoch))
            else:
                self.events.put(("done", (name, result, done), epoch))

        future.add_done_callback(completed)

    def _close_failed_connection(self, error: Exception) -> list[str]:
        """Worker-only cleanup: close every handle before displaying the error.

        Keep the single TLCamera SDK alive until process exit (recreating it
        causes native 1004), but release its camera/trigger session immediately.
        """
        details = []
        if self.store is not None and not self.store.closed:
            try:
                self.store.finalize("error", error=str(error))
            except Exception as exc:
                details.append(f"Could not finalize saved session: {exc}")
        for device in (self.camera, self.stage):
            if device is not None:
                try:
                    device.close()
                except Exception as exc:
                    details.append(f"Device cleanup: {exc}")
                    # A stop timeout can still leave a successfully closed XA
                    # handle. A native Close/Shutdown failure requires process exit.
                    if not (isinstance(device, XaLinearStage)
                            and str(exc).startswith("Stop could not be confirmed:")
                            and "Close failed:" not in str(exc) and "Shutdown failed:" not in str(exc)):
                        self._must_restart = True
        return details

    def _run_operation(self, function, epoch):
        # Preview, position polling and operator actions share this executor.
        # Failed connections invalidate already queued calls before they run.
        if self._fault_event.is_set() or epoch != self._connection_epoch:
            raise _OperationAborted()
        try:
            return function()
        except Exception as exc:
            self._fault_event.set()
            self.stop_event.set()
            details = self._close_failed_connection(exc)
            if details:
                raise RuntimeError(f"{exc}\n" + "\n".join(details)) from exc
            raise

    def _queue_error_cleanup(self, name: str, exc: Exception) -> None:
        """Handle errors from Tk callbacks/STOP after any active worker ends."""
        if self._fault_event.is_set():
            return
        self._fault_event.set()
        self.stop_event.set()
        self.preview_var.set(False)
        self.busy = "closing devices after error"
        epoch = self._connection_epoch
        self._update_controls()
        def cleanup():
            details = self._close_failed_connection(exc)
            detail = RuntimeError(f"{exc}\n" + "\n".join(details)) if details else exc
            self.events.put(("error", (name, detail), epoch))
        self.executor.submit(cleanup)

    def _handle_operation_error(self, name, exc):
        # Cleanup has finished on the worker. Do not permit reconnect before it.
        self._connection_epoch += 1
        self.busy = None
        self.scan_active = False
        self.session_finished = bool(self.store is not None and self.store.closed)
        self._finalize_prepared_session("error", error=str(exc))
        self.camera = self.stage = None
        self.camera_settings = self.stage_status = None
        self._latest_frame = None
        self._preview_pending = self._stage_poll_pending = False
        self.preview_var.set(False)
        self.camera_status_var.set("Camera: disconnected")
        self.stage_status_var.set("Stage: disconnected")
        self.stage_detail_var.set("Devices closed after an error. Reconnect before another capture.")
        self.position_var.set("Current Z: not read")
        self._fault_event.clear()
        self._log(f"Error during {name}: {exc}. Device cleanup finished; saved files retained.")
        self._update_controls()
        instruction = ("A native handle could not be confirmed closed. Close this application and "
                       "launch it again before reconnecting." if self._must_restart else
                       "Devices have been disconnected. Reconnect before trying again.")
        messagebox.showerror("Z-scan", f"{name}: {exc}\n\n{instruction}\nSaved files were retained.", parent=self)

    def _poll_events(self) -> None:
        if self._closing:
            return
        try:
            while True:
                event = self.events.get_nowait()
                kind, payload = event[:2]
                if len(event) == 3 and event[2] != self._connection_epoch:
                    continue
                if kind == "done":
                    name, result, callback = payload
                    if self._fault_event.is_set():
                        # A background completed just before a preview/STOP failure.
                        if isinstance(result, MeasurementWorkflow) and not result.store.closed:
                            result.store.finalize("error", error="Connection failed before delivery")
                        continue
                    self.busy = None
                    try:
                        callback(result)
                        self._invalidate_after_emergency(name)
                        self._update_controls()
                    except Exception as exc:
                        self._queue_error_cleanup(name, exc)
                elif kind == "error":
                    name, exc = payload
                    self._handle_operation_error(name, exc)
                elif kind == "preview":
                    self._preview_pending = False
                    if not self._fault_event.is_set():
                        self._show_frame(payload)
                elif kind == "stage_status":
                    self._stage_poll_pending = False
                    if not self._fault_event.is_set():
                        try:
                            self._show_stage_status(payload)
                            self._update_controls()
                        except Exception as exc:
                            self._queue_error_cleanup("stage status", exc)
                elif kind == "preview_error":
                    self._handle_operation_error("camera preview", payload)
                elif kind == "emergency_error":
                    self._queue_error_cleanup("emergency stop", payload)
                elif kind == "progress" and not self._fault_event.is_set():
                    self._handle_progress(*payload)
        except Empty:
            pass
        self.after(50, self._poll_events)

    def _stage_status_tick(self) -> None:
        """Refresh readiness without occupying busy or creating another SDK session."""
        if self._closing:
            return
        if (self.stage is not None and self.busy is None and not self.scan_active
                and not self._stage_poll_pending and not self._fault_event.is_set()):
            self._stage_poll_pending = True
            stage, epoch = self.stage, self._connection_epoch
            future = self.executor.submit(self._run_operation, stage.status, epoch)
            def completed(task):
                try:
                    status = task.result()
                except _OperationAborted:
                    return
                except Exception as exc:
                    self.events.put(("error", ("stage status", exc), epoch))
                else:
                    self.events.put(("stage_status", status, epoch))
            future.add_done_callback(completed)
        self.after(750, self._stage_status_tick)

    def _invalidate_after_emergency(self, operation: str) -> None:
        if (operation != "scan" and self.emergency_event.is_set() and
                self.store is not None and not self.session_finished):
            self._finalize_prepared_session("emergency")
            self._log("Emergency stop invalidated preparation; saved files were retained.")

    def _handle_progress(self, kind: str, value: object) -> None:
        if kind == "background_progress":
            current, total = value
            self.status_var.set(f"Capturing background: {current}/{total}")
        elif kind == "background_frame":
            self._show_frame(value)
        elif kind == "moving":
            current, total, z_mm = value
            self.progress_var.set(f"{current}/{total} · moving to {z_mm:.4f} mm")
        elif kind == "frame":
            current, total, frame, metrics, normalized, stage_status = value
            self._show_frame(frame)
            self.live_metrics_var.set(
                f"Actual Z {stage_status.position_mm:.4f} mm   ·   "
                f"OA {metrics.oa:,.0f}   ·   CA {metrics.ca:,.0f}   ·   "
                f"OA/OA_ref {normalized.t_oa:.5f}   ·   CA/OA_ref {normalized.t_ca:.5f}   ·   "
                f"{'SATURATED' if metrics.saturated_pixels else 'saturation'} "
                f"{100 * metrics.saturation_fraction:.6f}% ({metrics.saturated_pixels} px)"
            )
        elif kind == "point":
            point: PointResult = value
            self._points.append(point)
            self.progress_var.set(f"{len(self._points)} / {self._scan_points} positions")
            self._redraw_plots()
        elif kind == "reference":
            frame, metrics, stage_status = value
            self._show_frame(frame)
        elif kind == "stop_error":
            self._log(f"Stage stop could not be confirmed: {value}")

    def _refresh_devices(self) -> None:
        if self.backend_var.get() == "Simulation":
            self.camera_combo.configure(values=("SIM-CS165CU-001",))
            self.stage_combo.configure(values=(self._simulated_stage_serial(),))
            self.camera_serial_var.set("SIM-CS165CU-001")
            self.stage_serial_var.set(self._simulated_stage_serial())
            self._log("Simulated devices available.")
            return

        def search() -> tuple[list[str], list[str]]:
            cameras = [item.serial for item in discover_thorlabs_cameras()]
            stages = [item.serial for item in discover_stage()]
            return cameras, stages

        # Read Tk state on the UI thread, before the worker is submitted.
        discover_stage = discover_tdc001_stages if self.controller_var.get() == TDC_BACKEND else discover_xa_stages

        def found(value: object) -> None:
            cameras, stages = value
            self.camera_combo.configure(values=cameras)
            self.stage_combo.configure(values=stages)
            if len(cameras) == 1:
                self.camera_serial_var.set(cameras[0])
            if len(stages) == 1:
                self.stage_serial_var.set(stages[0])
            self._log(f"Detected: {len(cameras)} camera(s) and {len(stages)} controller(s).")

        self._submit("device search", search, found)

    def _connect(self) -> None:
        """Connect and read actual controls; homing is a separate user action."""
        if self._must_restart:
            self._log("Restart the interface to release the failed native SDK session before reconnecting.")
            return
        if self.camera is not None or self.stage is not None:
            self._log("These devices are already connected. Disconnect before changing them.")
            return
        simulation = self.backend_var.get() == "Simulation"
        camera_serial = self.camera_serial_var.get().strip()
        stage_serial = self.stage_serial_var.get().strip()
        if simulation:
            camera_serial = camera_serial or "SIM-CS165CU-001"
            stage_serial = stage_serial or self._simulated_stage_serial()
        if not camera_serial or not stage_serial:
            self._log("Select the camera and motor controller serials.")
            return

        stage_type = Tdc001Stage if self.controller_var.get() == TDC_BACKEND else XaLinearStage
        def connect():
            camera = SimulatedCamera() if simulation else ThorlabsCamera()
            stage = SimulatedStage() if simulation else stage_type()
            try:
                camera.open(camera_serial)
                stage_status = stage.open(stage_serial)
                return camera, stage, camera.read_controls(), stage_status
            except Exception as exc:
                # Neither handle is adopted by the UI until both opens succeed.
                if isinstance(exc, AptCleanupError):
                    self._must_restart = True
                cleanup_errors = []
                for device in (camera, stage):
                    try:
                        device.close()
                    except Exception as closing_error:
                        cleanup_errors.append(str(closing_error))
                        if "Close failed:" in str(closing_error) or "Shutdown failed:" in str(closing_error):
                            self._must_restart = True
                if cleanup_errors:
                    raise RuntimeError(f"{exc}\nCleanup: " + "; ".join(cleanup_errors)) from exc
                raise

        def connected(value):
            self.camera, self.stage, controls, status = value
            self._show_camera_controls(controls)
            self._show_stage_status(status)
            self._preferences["backend"] = self.backend_var.get()
            self._preferences["save_png"] = "true" if self.save_png_var.get() else "false"
            if not simulation:
                self._preferences.update(camera_serial=camera_serial, stage_serial=stage_serial,
                                         stage_backend=self.controller_var.get())
            try:
                save_preferences(self._preferences, self._preferences_path)
            except OSError as exc:
                self._log(f"Device selections could not be saved: {exc}")
            settings = controls.settings
            if not (settings.width >= 542 and settings.height >= 726):
                self.roi_x_var.set(str(settings.width // 2 - 5))
                self.roi_y_var.set(str(settings.height // 2 - 5))
            self._log("Devices connected. You can adjust the camera and capture background without homing.")
            self._start_preview()

        self._submit("connect", connect, connected)

    def _show_camera_controls(self, controls: CameraControls) -> None:
        """Use camera-reported limits instead of imposing guessed gain ranges."""
        settings = controls.settings
        self.camera_settings = settings
        self._camera_controls = controls
        self._gain_supported = controls.gain_supported
        self.exposure_var.set(f"{settings.exposure_ms:.6g}")
        self.gain_var.set(f"{settings.gain_db:.6g}")
        self.exposure_entry.configure(from_=controls.exposure_min_ms, to=controls.exposure_max_ms)
        self.gain_entry.configure(from_=controls.gain_min_db, to=controls.gain_max_db)
        gain = (f"Gain: {controls.gain_min_db:g}–{controls.gain_max_db:g} dB" if controls.gain_supported
                else "This camera does not support adjustable gain")
        self.camera_range_var.set(f"Exposure: {controls.exposure_min_ms:g}–{controls.exposure_max_ms:g} ms. {gain}.")
        self.camera_status_var.set(f"Camera: {settings.model} · {settings.serial} · {settings.width}×{settings.height} · {settings.bit_depth} bits")

    def _read_camera_controls(self) -> None:
        if self.camera is None:
            return
        previous = self.camera_settings
        def read():
            return self.camera.read_controls()
        def shown(controls):
            if previous != controls.settings and self.store is not None:
                self._finalize_prepared_session("camera_changed")
            self._show_camera_controls(controls)
            self._log("Exposure and gain read from the camera.")
        self._submit("read camera", read, shown)

    def _show_stage_status(self, status: StageStatus) -> None:
        self.stage_status = status
        self.stage_detail_var.set(status.details or ("Moving" if status.moving else "Stationary"))
        self.position_var.set(f"Current Z: {status.position_mm:.4f} mm")
        state = "homing" if status.status_bits is not None and status.status_bits & 0x200 else "moving" if status.moving else "faulted" if status.faulted else "homed" if status.homed else "home required for movement"
        self.stage_status_var.set(f"Stage: {status.serial} · Z={status.position_mm:.4f} mm · {state}")
        if status.faulted:
            raise RuntimeError("Motor controller reports a fault: " + (status.details or "invalid stage position/status"))

    def _read_position(self) -> None:
        if self.stage is not None:
            self._submit("read position", lambda: self.stage.status(), self._show_stage_status)

    def _jog(self, direction: int) -> None:
        self._move_stage(direction)

    def _move_stage(self, jog_direction: int | None = None) -> None:
        """Manual absolute/relative positioning retains the hardware travel limits."""
        if self.stage is None:
            return
        try:
            value = float(self.move_z_var.get() if jog_direction is None else self.jog_step_var.get())
            if not math.isfinite(value) or (jog_direction is not None and value <= 0):
                raise ValueError("Enter a finite target or a positive jog step.")
            if self.home_required or self.stage_status is None or not self.stage_status.homed:
                raise ValueError("Home before moving the stage.")
        except ValueError as exc:
            self._log(str(exc))
            return
        self.stop_event.clear()
        def move():
            target = value if jog_direction is None else self.stage.status().position_mm + jog_direction * value
            return self.stage.move_to(target, cancel_event=self.stop_event)
        def moved(status):
            self._show_stage_status(status)
            self._log(f"Stage at Z={status.position_mm:.4f} mm.")
        self._submit("manual movement", move, moved)

    def _disconnect(self) -> None:
        if self.camera is None or self.stage is None:
            return

        def close() -> None:
            assert self.camera is not None and self.stage is not None
            try:
                self.camera.close()
            finally:
                self.stage.close()

        def closed(_value: object) -> None:
            self._connection_epoch += 1
            self._finalize_prepared_session("disconnected")
            self.camera = None
            self.stage = None
            self.camera_settings = None
            self.stage_status = None
            self.preview_var.set(False)
            self.camera_status_var.set("Camera: disconnected")
            self.stage_status_var.set("Stage: disconnected")
            self.stage_detail_var.set("Stage: disconnected")
            self.position_var.set("Current Z: not read")
            self._latest_frame = None
            self._log("Devices disconnected.")

        self._submit("disconnect", close, closed)

    def _apply_camera(self) -> None:
        if self.camera is None:
            return
        try:
            exposure, gain = float(self.exposure_var.get()), float(self.gain_var.get())
            if not (math.isfinite(exposure) and math.isfinite(gain)):
                raise ValueError("Exposure and gain must be finite.")
            controls = getattr(self, "_camera_controls", None)
            if controls is not None:
                # Invalid typed values should not disarm/close a perfectly healthy camera.
                if not controls.exposure_min_ms <= exposure <= controls.exposure_max_ms:
                    raise ValueError("Exposure is outside the camera-reported range shown above.")
                if not controls.gain_min_db <= gain <= controls.gain_max_db:
                    raise ValueError("Gain is outside the camera-reported range shown above.")
        except ValueError as exc:
            self._log(str(exc))
            return
        def apply():
            self.camera.configure(exposure, gain)
            return self.camera.read_controls()
        def applied(controls):
            self._finalize_prepared_session("camera_changed")
            self._latest_frame = None
            self._show_camera_controls(controls)
            self._select_source("Camera")
            self._log("Settings applied. Capture a new background with this exposure and gain.")
        self._submit("camera settings", apply, applied)

    def _home(self) -> None:
        if self.stage is None:
            return
        self.stop_event.clear()
        def home():
            return self.stage.home(timeout_seconds=120.0, cancel_event=self.stop_event)
        def homed(status):
            # Homing changes the stage origin, but never the dark-camera image.
            if self.workflow is not None and self.workflow.reference_metrics is not None:
                self._reuse_background("home_changed", self.workflow.roi)
            self._show_stage_status(status)
            self.home_required = False
            self.stop_event.clear()
            self.emergency_event.clear()
            self._log("Homing complete. Background retained; retake the reference if one was prepared.")
        self._submit("home", home, homed)

    def _read_roi(self) -> Roi:
        if self.camera_settings is None:
            raise ValueError("Connect the camera before defining the ROI.")
        roi = Roi(int(self.roi_x_var.get()), int(self.roi_y_var.get()),
                  int(self.roi_w_var.get()), int(self.roi_h_var.get()))
        if roi.width <= 0 or roi.height <= 0 or roi.x < 0 or roi.y < 0:
            raise ValueError("ROI origin must be nonnegative and its dimensions positive.")
        if roi.x + roi.width > self.camera_settings.width or roi.y + roi.height > self.camera_settings.height:
            raise ValueError("The closed-aperture ROI extends outside the sensor.")
        return roi

    def _session_metadata(self, roi: Roi) -> dict:
        """Optional descriptive fields must not prevent looking at camera frames."""
        wavelength_text = self.wavelength_var.get().strip()
        wavelength = float(wavelength_text) if wavelength_text else None
        if wavelength is not None and (not math.isfinite(wavelength) or wavelength <= 0):
            raise ValueError("Wavelength must be positive or left blank.")
        return dict(app_version=APP_VERSION, sample=self.sample_var.get().strip() or "sample",
                    wavelength_nm=wavelength, camera=asdict(self.camera_settings),
                    stage_serial=self.stage_status.serial if self.stage_status else "",
                    closed_roi=asdict(roi), open_roi="full_frame", device_mode=self.backend_var.get(),
                    normalization_policy=NORMALIZATION_POLICY,
                    stage_backend=self.controller_var.get(), stage_model="MTS50-Z8",
                    saturation_policy="warn_only; any raw pixel at ADC maximum; never auto-stop",
                    background_policy="median_dark_frames; signed_float_subtraction")

    def _capture_background(self) -> None:
        """Every retake creates a new session; previous calibration files survive."""
        if self.camera is None or self.stage is None or self.camera_settings is None:
            self._log("Connect the devices before capturing background.")
            return
        try:
            roi = self._read_roi()
            count = int(self.dark_count_var.get())
            if not 1 <= count <= 100:
                raise ValueError("Dark frames: 1 to 100.")
            metadata = self._session_metadata(roi)
            output = Path(self.output_var.get()).expanduser()
        except (ValueError, OSError) as exc:
            self._log(str(exc))
            return
        self.stop_event.clear()
        camera, stage = self.camera, self.stage
        save_png = self.save_png_var.get()
        def capture():
            store = SessionStore(output, metadata, save_png=save_png)
            workflow = MeasurementWorkflow(camera, stage, store, roi,
                lambda kind, value: self.events.put(("progress", (kind, value))))
            try:
                workflow.capture_background(count, self.stop_event)
            except Exception as exc:
                store.finalize("error", error=str(exc))
                raise
            return workflow
        def captured(workflow):
            self._finalize_prepared_session("background_replaced")
            self.workflow, self.store = workflow, workflow.store
            self.session_finished = False
            self._background_image = workflow.background
            self.background_detail_var.set(self._array_summary(workflow.background))
            self.dark_status_var.set(f"Background: median of {count} frames · saved")
            self._points.clear()
            self._redraw_plots()
            self._select_source("Background")
            self._log(f"Background saved in {self.store.session_dir}. Restore the light for the reference.")
        self._submit("background", capture, captured)

    def _reuse_background(self, reason: str, roi: Roi) -> None:
        """Fork calibration rather than overwrite a previous illuminated reference."""
        if self.workflow is None or self.workflow.background is None:
            return
        previous = self.store
        background = self.workflow.background.copy()
        count = previous.manifest["background"]["frame_count"]
        metadata = self._session_metadata(roi)
        metadata["background_reused_from"] = str(previous.session_dir)
        store = SessionStore(self.output_var.get(), metadata, save_png=self.save_png_var.get())
        try:
            store.save_background(background, frame_count=count, settings=self.camera_settings,
                                  captured_at=previous.manifest["background"]["captured_at"])
        except Exception as exc:
            store.finalize("error", error=str(exc))
            raise
        self._finalize_prepared_session(reason)
        workflow = MeasurementWorkflow(self.camera, self.stage, store, roi,
            lambda kind, value: self.events.put(("progress", (kind, value))))
        workflow.background = background
        self.workflow, self.store = workflow, store
        self._background_image = background
        self.background_detail_var.set(self._array_summary(background))
        self.dark_status_var.set(f"Background: {count} frames · retained")
        self._draw_views()

    def _apply_roi(self) -> None:
        """Changing the analysis aperture preserves dark pixels and archives reference."""
        if self.busy is not None or self.scan_active:
            return
        try:
            roi = self._read_roi()
            if self.workflow is not None and roi != self.workflow.roi:
                self._reuse_background("roi_changed", roi)
                self._log("ROI applied. Background retained; capture a reference for this ROI.")
            else:
                self._log("ROI applied to the image.")
            self._draw_views()
            self._update_controls()
        except (ValueError, OSError) as exc:
            self._log(str(exc))

    def _capture_reference(self) -> None:
        """Default capture reads current Z without requiring home or moving the stage."""
        if self.workflow is None or self.workflow.background is None or self.stage is None:
            self._log("Capture background first, then restore the light.")
            return
        try:
            z_mm = float(self.reference_z_var.get()) if self.reference_move_var.get() else None
            if z_mm is not None and (not math.isfinite(z_mm) or not 0 <= z_mm <= 50):
                raise ValueError("Reference Z must be between 0 and 50 mm.")
            roi = self._read_roi()
            if self.workflow.reference_metrics is not None or self.session_finished or roi != self.workflow.roi:
                self._reuse_background("reference_replaced", roi)
        except (ValueError, OSError) as exc:
            self._log(str(exc))
            return
        self.stop_event.clear()
        workflow = self.workflow
        def capture():
            return workflow.capture_reference(z_mm, stop_event=self.stop_event)
        def captured(value):
            frame, metrics, status = value
            self._reference_frame = frame
            self._show_stage_status(status)
            self.reference_detail_var.set(f"Z={status.position_mm:.4f} mm · OA={metrics.oa:,.0f} · CA={metrics.ca:,.0f}")
            self.reference_status_var.set(f"Reference: actual Z {status.position_mm:.4f} mm · saved")
            self._show_frame(frame)
            self._select_source("Reference")
            self._log(f"Reference saved in {self.store.session_dir}. You can inspect or retake it.")
        self._submit("reference", capture, captured)

    def _read_plan(self) -> ScanPlan:
        plan = ScanPlan(
            start_mm=float(self.start_var.get()), stop_mm=float(self.stop_var.get()),
            points=int(self.points_var.get()), frames_per_point=int(self.frames_var.get()),
            settle_seconds=float(self.settle_var.get()),
        )
        plan.validate()
        return plan

    def _start_scan(self) -> None:
        if self.workflow is None or self.store is None or self.stage is None:
            return
        try:
            plan = self._read_plan()
            if self.workflow.reference_metrics is None:
                raise ValueError("Capture the reference first.")
            if self._read_roi() != self.workflow.roi:
                raise ValueError("Apply the ROI and capture its reference before starting.")
            if self.workflow.reference_metrics.oa <= 0:
                raise ValueError("The reference OA integral must be positive.")
            if self.home_required or self.stage_status is None or not self.stage_status.homed:
                raise ValueError("Home before starting.")
            if self.camera_settings is None:
                raise ValueError("Camera unavailable.")
            estimated = (plan.points * plan.frames_per_point *
                         self.camera_settings.width * self.camera_settings.height * 2)
            free = shutil.disk_usage(self.store.session_dir).free
            if free < estimated * 1.2:
                raise ValueError("Insufficient free space to save all raw images.")
        except (ValueError, OSError) as exc:
            messagebox.showwarning("Scan", str(exc), parent=self)
            return
        if not messagebox.askokcancel(
            "Start Z-scan",
            f"The sample will move from {plan.start_mm:.3f} to {plan.stop_mm:.3f} mm "
            f"across {plan.points} positions; saving {plan.points * plan.frames_per_point} frames."
            "\nConfirm that the travel path is clear.", parent=self
        ):
            return
        self.stop_event.clear()
        self.emergency_event.clear()
        self._points.clear()
        self._scan_points = plan.points
        self.scan_active = True
        self.preview_var.set(False)
        self.progress_var.set(f"0 / {plan.points} positions")
        self._redraw_plots()
        self.tabs.select(self.scan_tab)

        def scan() -> str:
            assert self.workflow is not None and self.store is not None
            try:
                self.store.update_metadata(scan_plan=asdict(plan))
                points = self.workflow.run(plan, self.stop_event)
                self.store.update_metadata(observed_extrema=observed_extrema(points))
            except ScanStopped as exc:
                self.store.finalize("emergency" if self.emergency_event.is_set() else "stopped",
                                    error=str(exc))
                return "emergency" if self.emergency_event.is_set() else "stopped"
            except Exception as exc:
                self.store.finalize("error", error=str(exc))
                raise
            self.store.finalize("complete")
            return "complete"

        def finished(value: object) -> None:
            self.scan_active = False
            self.session_finished = True
            if value == "emergency":
                self.home_required = True
                self._log("Emergency stop: partial scan saved. Home before another measurement.")
            elif value == "stopped":
                self._log("Scan stopped; acquired data were saved.")
            else:
                self._log(f"Scan complete: {len(self._points)} positions saved in {self.store.session_dir}")
                extrema = self.store.manifest["metadata"]["observed_extrema"]
                self._log(
                    f"Observed OA minimum {extrema['oa']['minimum']['value']:.5f}; "
                    f"CA minimum {extrema['ca']['minimum']['value']:.5f}, "
                    f"maximum {extrema['ca']['maximum']['value']:.5f}, "
                    f"peak-to-valley {extrema['ca']['peak_to_valley']:.5f}."
                )

        self._submit("scan", scan, finished)
        self._update_controls()

    def _stop_scan(self) -> None:
        if self.scan_active:
            self.stop_event.set()
            self._log("Stop requested; previously saved data will be retained.")

    def _emergency_stop(self) -> None:
        if self.stage is None:
            return
        self.emergency_event.set()
        self.stop_event.set()
        self.home_required = True
        if self.busy is None and not self.scan_active and self.store is not None:
            self._finalize_prepared_session("emergency")

        stage, epoch = self.stage, self._connection_epoch
        def stop() -> None:
            try:
                stage.stop(immediate=True)
            except Exception as exc:
                self.events.put(("emergency_error", exc, epoch))

        threading.Thread(target=stop, daemon=True, name="zscan-stop").start()
        self._log("Emergency stop requested. Homing will be required again.")
        self._update_controls()

    def _finalize_prepared_session(self, reason: str, error: str | None = None) -> None:
        if self.store is not None and not self.store.closed:
            try:
                self.store.finalize(reason, error=error)
            except Exception as exc:
                self._log(f"Could not finalize the previous session: {exc}")
        self.store = None
        self.workflow = None
        self.session_finished = False
        self.dark_status_var.set("Background: pending")
        self.reference_status_var.set("Reference: pending")
        self._background_image = None
        self._reference_frame = None
        self.background_detail_var.set("No background")
        self.reference_detail_var.set("No reference")
        self._draw_views()

    def _new_session(self) -> None:
        if self.scan_active:
            return
        self._finalize_prepared_session("superseded")
        self._points.clear()
        self._redraw_plots()
        self.progress_var.set("0 / 0 positions")
        self._log("New session prepared. Capture background.")
        self._update_controls()

    def _start_preview(self) -> None:
        self.preview_var.set(True)
        self._select_source("Camera")
        self._update_controls()

    def _stop_preview(self) -> None:
        self.preview_var.set(False)
        self._update_controls()

    def _snapshot(self) -> None:
        if self.camera is None:
            return
        camera = self.camera
        def shown(frame):
            self._show_frame(frame)
            self._select_source("Camera")
        self._submit("image", lambda: camera.capture(timeout_seconds=5.0), shown)

    def _preview_tick(self) -> None:
        """Serialize acquisition with hardware work without locking out buttons."""
        if self._closing:
            return
        if (self.preview_var.get() and self.camera is not None and self.busy is None
                and not self.scan_active and not self._preview_pending and not self._fault_event.is_set()):
            self._preview_pending = True
            camera, epoch = self.camera, self._connection_epoch
            future = self.executor.submit(self._run_operation,
                lambda: camera.capture(timeout_seconds=5.0), epoch)
            def completed(task):
                try:
                    self.events.put(("preview", task.result(), epoch))
                except _OperationAborted:
                    return
                except Exception as exc:
                    self.events.put(("preview_error", exc, epoch))
            future.add_done_callback(completed)
        self.after(350, self._preview_tick)

    def _show_frame(self, frame: Frame) -> None:
        self._latest_frame = frame
        self._draw_views()

    def _update_saturation_alert(self, frame: Frame | None) -> None:
        """Latest acquired RAW image; switching gallery views cannot hide this alert."""
        if frame is None:
            self.saturation_var.set("Saturation: no camera image")
            self.saturation_label.configure(style="Saturation.Wait.TLabel")
            return
        result = raw_saturation(frame.pixels, frame.settings.bit_depth)
        prefix = "SATURATION" if result.detected else "Saturation"
        message = (f"{prefix}: {result.saturated_pixels:,} px "
                   f"({100 * result.fraction:.6f}%) · "
                   f"raw peak {result.raw_peak:g} / {result.level} DN")
        if result.detected:
            message += " · measurement continues"
        self.saturation_var.set(message)
        self.saturation_label.configure(
            style="Saturation.Alert.TLabel" if result.detected else "Saturation.Clear.TLabel")

    @staticmethod
    def _array_summary(array: np.ndarray) -> str:
        return f"Min {float(np.min(array)):.1f} · mean {float(np.mean(array)):.1f} · max {float(np.max(array)):.1f} counts"

    def _select_source(self, source: str) -> None:
        self.image_source_var.set(source)
        self._draw_views()

    def _display_image(self, array: np.ndarray) -> Image.Image:
        """Display conversion only; saved raw images and signed sums stay unchanged."""
        if self.autoscale_var.get():
            low, high = np.percentile(array, [1, 99.8])
        else:
            low, high = 0.0, float((1 << (self.camera_settings.bit_depth if self.camera_settings else 10)) - 1)
        high = max(high, low + 1)
        display = np.clip((array.astype(np.float32) - low) * (255.0 / (high - low)), 0, 255).astype(np.uint8)
        return Image.fromarray(display).convert("RGB")

    def _draw_views(self) -> None:
        if not hasattr(self, "image_canvases"):
            return
        self._update_saturation_alert(self._latest_frame)
        self.image_detail_label.configure(wraplength=max(250, self.image_canvas.winfo_width() - 10))
        source = self.image_source_var.get()
        if source == "Camera":
            array = self._latest_frame.pixels if self._latest_frame else None
        elif source == "Background":
            array = self._background_image
        else:
            array = self._reference_frame.pixels if self._reference_frame else None
            if source == "Reference − background" and array is not None:
                array = array.astype(np.float64) - self._background_image if self._background_image is not None else None
        if array is None:
            self.image_detail_var.set(f"{source}: no image yet. Capture or select another view.")
            for label in (self.image_detail_label, self.full_image_detail_label):
                label.configure(style="TLabel")
            for canvas in self.image_canvases:
                canvas.delete("all")
                if canvas.winfo_ismapped():
                    canvas.create_text(canvas.winfo_width() // 2, canvas.winfo_height() // 2,
                                       text=f"{source} · no capture", fill=getattr(self, "palette", {}).get("muted", "#b9c7da"))
        else:
            image = self._display_image(array)
            try:
                roi = self.workflow.roi if self.workflow is not None else self._read_roi()
            except (ValueError, tk.TclError):
                roi = None
            for canvas in self.image_canvases:
                if not canvas.winfo_ismapped():
                    continue
                width, height = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
                scale = min(width / image.width, height / image.height)
                size = max(1, int(image.width * scale)), max(1, int(image.height * scale))
                shown = image.resize(size, Image.Resampling.BILINEAR)
                photo = ImageTk.PhotoImage(shown)
                self._image_photos[canvas] = photo
                left, top = (width - size[0]) // 2, (height - size[1]) // 2
                self._image_geometry[canvas] = (left, top, size[0], size[1])
                canvas.delete("all")
                canvas.create_image(left, top, image=photo, anchor="nw")
                if roi is not None:
                    canvas.create_rectangle(left + roi.x * scale, top + roi.y * scale,
                                            left + (roi.x + roi.width) * scale, top + (roi.y + roi.height) * scale,
                                            outline="#22d3ee", width=2)
            scale_text = "auto display scale" if self.autoscale_var.get() else "fixed sensor scale"
            detail = f"{source} · {array.shape[1]}×{array.shape[0]} · {self._array_summary(array)} · {scale_text}"
            frame = self._latest_frame if source == "Camera" else self._reference_frame
            if frame is not None and source != "Background":
                detail += f" · {frame.settings.exposure_ms:g} ms · {frame.settings.gain_db:g} dB"
            # The corrected-reference view still reports clipping in the original
            # reference, never in its background-subtracted or rescaled display.
            raw = self._reference_frame.pixels if source == "Reference − background" else array
            bit_depth = (frame.settings.bit_depth if frame is not None else
                         self.camera_settings.bit_depth if self.camera_settings else 10)
            saturation = raw_saturation(raw, bit_depth)
            name = "SATURATED RAW" if saturation.detected else "raw saturation"
            detail += (f" · {name} {100 * saturation.fraction:.6f}% "
                       f"({saturation.saturated_pixels} px; limit {saturation.level} DN)")
            for label in (self.image_detail_label, self.full_image_detail_label):
                label.configure(style="SaturatedImage.TLabel" if saturation.detected else "TLabel")
            if source == "Camera" and self._background_image is not None and roi is not None:
                metrics = analyze(array, self._background_image, roi, self.camera_settings.bit_depth)
                detail += f" · OA={metrics.oa:,.0f} · CA={metrics.ca:,.0f} (background subtracted)"
            self.image_detail_var.set(detail)
        # Thumbnails remain separate from live frames so the saved images are identifiable.
        signature = (id(self._background_image), id(self._reference_frame), self.autoscale_var.get())
        if signature != getattr(self, "_gallery_signature", None):
            self._gallery_signature = signature
            for name, data, label in (("background", self._background_image, self.background_thumb),
                                      ("reference", self._reference_frame.pixels if self._reference_frame else None, self.reference_thumb)):
                if data is None:
                    label.configure(image="", text="No capture", height=6)
                    self._thumb_photos.pop(name, None)
                else:
                    image = self._display_image(data)
                    image.thumbnail((180, 110), Image.Resampling.BILINEAR)
                    photo = ImageTk.PhotoImage(image)
                    self._thumb_photos[name] = photo
                    label.configure(image=photo, text="", height=0)

    def _image_roi_click(self, event) -> None:
        """Convert the clicked image point to sensor pixels, independent of resizing."""
        if self.busy is not None or self.scan_active or self.camera_settings is None:
            return
        geometry = self._image_geometry.get(event.widget)
        if geometry is None:
            return
        left, top, width, height = geometry
        if not (left <= event.x < left + width and top <= event.y < top + height):
            return
        try:
            roi = self._read_roi()
            x = int((event.x - left) / width * self.camera_settings.width) - roi.width // 2
            y = int((event.y - top) / height * self.camera_settings.height) - roi.height // 2
            self.roi_x_var.set(str(max(0, min(x, self.camera_settings.width - roi.width))))
            self.roi_y_var.set(str(max(0, min(y, self.camera_settings.height - roi.height))))
            self._apply_roi()
        except ValueError as exc:
            self._log(str(exc))

    def _redraw_plots(self) -> None:
        for ax in (self.ax_norm, self.ax_ratio, self.ax_centroid, self.ax_saturation):
            ax.clear()
            ax.grid(alpha=0.25)
            ax.set_xlabel("Actual Z (mm)")
        self.ax_ca.clear()
        self.ax_norm.set_title("OA and CA divided by reference OA")
        self.ax_norm.set_ylabel("OA / OA_ref", color="#bb3333")
        self.ax_ca.set_ylabel("CA / OA_ref", color="#3156a4")
        self.ax_norm.tick_params(axis="y", labelcolor="#bb3333")
        self.ax_ca.tick_params(axis="y", labelcolor="#3156a4")
        self.ax_ratio.set_title("CA / OA at each Z")
        self.ax_centroid.set_title("Beam centroid")
        self.ax_centroid.set_ylabel("Pixels")
        self.ax_saturation.set_title("Raw saturation")
        self.ax_saturation.set_ylabel("% of pixels")
        if self._points:
            z = [p.actual_mm for p in self._points]
            oa = [p.normalized.t_oa for p in self._points]
            ca = [p.normalized.t_ca for p in self._points]
            ratio = [p.normalized.ratio for p in self._points]
            oa_line, = self.ax_norm.plot(z, oa, "o-", color="#bb3333", label="OA / OA_ref", markersize=3)
            ca_line, = self.ax_ca.plot(z, ca, "o-", color="#3156a4", label="CA / OA_ref", markersize=3)
            self.ax_norm.legend([oa_line, ca_line], ["OA / OA_ref", "CA / OA_ref"],
                                loc="best", fontsize=8)
            self.ax_ratio.plot(z, ratio, "o-", color="#26844c", markersize=3)
            self.ax_centroid.plot(z, [p.metrics.centroid_x for p in self._points],
                                  ".-", label="X", markersize=3)
            self.ax_centroid.plot(z, [p.metrics.centroid_y for p in self._points],
                                  ".-", label="Y", markersize=3)
            self.ax_centroid.legend(loc="best", fontsize=8)
            self.ax_saturation.plot(z, [100 * p.metrics.saturation_fraction for p in self._points],
                                    ".-", color="#b87520", markersize=3)
            saturated = [p for p in self._points if p.metrics.saturated_pixels > 0]
            if saturated:
                self.ax_saturation.scatter(
                    [p.actual_mm for p in saturated],
                    [100 * p.metrics.saturation_fraction for p in saturated],
                    color="#ef4444", marker="o", zorder=3, label="Saturated · scan continues")
                self.ax_saturation.legend(loc="best", fontsize=8)
            self.ax_saturation.set_ylim(bottom=0)
        palette = getattr(self, "palette", None)
        if palette:
            self.figure.set_facecolor(palette["background"])
            for ax in (self.ax_norm, self.ax_ratio, self.ax_centroid, self.ax_saturation):
                ax.set_facecolor(palette["plot"])
                ax.tick_params(colors=palette["foreground"])
                ax.xaxis.label.set_color(palette["foreground"])
                ax.yaxis.label.set_color(palette["foreground"])
                ax.title.set_color(palette["foreground"])
                for spine in ax.spines.values():
                    spine.set_color(palette["grid"])
        self.plot_canvas.draw_idle()

    def _update_controls(self) -> None:
        """Only running work disables controls; readiness explains every blocked capture."""
        if self._latest_frame is None:
            self._update_saturation_alert(None)
        connected = self.camera is not None and self.stage is not None
        idle = self.busy is None and not self.scan_active and not self._fault_event.is_set()
        calibrated = self.workflow is not None and self.workflow.background is not None
        referenced = calibrated and self.workflow.reference_metrics is not None
        homed = self.stage_status is not None and self.stage_status.homed and not self.home_required
        stationary = self.stage_status is not None and not self.stage_status.moving and not self.stage_status.faulted
        can_reference = connected and idle and calibrated and stationary and (not self.reference_move_var.get() or homed)
        can_start = connected and idle and referenced and not self.session_finished and homed and stationary
        self.backend_combo.configure(state="readonly" if not connected and idle else "disabled")
        self.controller_combo.configure(state="readonly" if not connected and idle else "disabled")
        for widget in (self.refresh_button, self.connect_button, self.camera_combo, self.stage_combo):
            widget.configure(state="normal" if not connected and idle else "disabled")
        if self._must_restart:
            self.connect_button.configure(state="disabled")
            self.refresh_button.configure(state="disabled")
        for widget in (self.disconnect_button, self.apply_camera_button, self.read_camera_button, self.home_button,
                       self.position_button, self.snapshot_button, self.dark_button, self.apply_roi_button):
            widget.configure(state="normal" if connected and idle else "disabled")
        self.exposure_entry.configure(state="normal" if connected and idle else "disabled")
        self.gain_entry.configure(state="normal" if connected and idle and self._gain_supported else "disabled")
        self.stop_stage_button.configure(state="normal" if connected else "disabled")
        for widget in (self.move_button, self.jog_minus_button, self.jog_plus_button):
            widget.configure(state="normal" if connected and idle and homed and stationary else "disabled")
        for widget in (self.move_entry, self.jog_entry):
            widget.configure(state="normal" if connected and idle else "disabled")
        self.preview_button.configure(state="normal" if connected and idle and not self.preview_var.get() else "disabled")
        self.pause_preview_button.configure(state="normal" if self.preview_var.get() else "disabled")
        self.reference_button.configure(state="normal" if can_reference else "disabled",
            text="Move and capture reference" if self.reference_move_var.get() else "Capture reference here")
        self.reference_move_check.configure(state="normal" if idle else "disabled")
        self.reference_z_entry.configure(state="normal" if idle and self.reference_move_var.get() else "disabled")
        # Do not spend preparation space on an unused destination in capture-here mode.
        for widget in (self.reference_z_label, self.reference_z_entry):
            if self.reference_move_var.get():
                widget.grid()
            else:
                widget.grid_remove()
        self.start_button.configure(state="normal" if can_start else "disabled")
        self.stop_button.configure(state="normal" if self.scan_active else "disabled")
        self.emergency_button.configure(state="normal" if connected else "disabled")
        self.new_session_button.configure(state="normal" if idle else "disabled")
        self.png_export_check.configure(state="normal" if idle and self.store is None else "disabled")
        for widget in (*self.roi_entries, self.output_entry, self.sample_entry, self.wavelength_entry, self.dark_count_entry):
            widget.configure(state="normal" if idle else "disabled")
        for widget in self.plan_entries:
            widget.configure(state="normal" if idle else "disabled")
        if not connected:
            hint = ("Restart this interface before reconnecting; native cleanup failed." if self._must_restart
                    else "Connect the devices to prepare a reference.")
        elif not idle:
            hint = f"Operation in progress: {self.busy or 'scan'}."
        elif not calibrated:
            hint = "1. Block the light and capture background. 2. Restore the light and capture reference."
        elif not stationary:
            hint = "Stage reports: " + (self.stage_status.details or "moving or faulted") + ". Use STOP before reconnecting if this state persists."
        elif self.reference_move_var.get() and not homed:
            hint = "Home before moving, or uncheck movement to capture here."
        elif referenced:
            hint = "Reference saved. You can retake it; the previous capture is retained."
        else:
            hint = "Ready to capture here. No homing or movement is required."
        self.reference_hint_var.set(hint)

    def _on_close(self) -> None:
        if self._closing:
            return
        if self.scan_active:
            if not self.stop_event.is_set():
                self._stop_scan()
            self.status_var.set("Stopping the scan before closing…")
            self.after(200, self._on_close)
            return
        if self.busy is not None:
            if self.busy in {"home", "reference", "manual movement"} and not self.emergency_event.is_set():
                self._emergency_stop()
            self.status_var.set("Waiting for the operation to finish before closing…")
            self.after(200, self._on_close)
            return
        self._closing = True
        self.preview_var.set(False)
        self._finalize_prepared_session("closed")
        try:
            if self.camera is not None:
                try:
                    self.camera.close()
                finally:
                    if self.stage is not None:
                        self.stage.close()
            elif self.stage is not None:
                self.stage.close()
        finally:
            self.executor.shutdown(wait=False, cancel_futures=True)
            # Cancel callbacks belonging to this Tk interpreter before destroying widgets.
            # This also prevents stale video/Matplotlib callbacks during repeated UI tests.
            for callback in self.tk.call("after", "info"):
                self.after_cancel(callback)
            self.destroy()


def main() -> None:
    validate_runtime()
    # The lock is held through normal shutdown and every recovery attempt.
    # A second launcher exits before constructing Tk or opening any SDK.
    with SingleInstance(PROJECT_ROOT) as instance:
        if not instance.acquired:
            print("Z-scan is already open. Reuse its window and connection.")
            instance.activate_existing()
            return
        from .diagnostics import configure_diagnostics
        log_path = configure_diagnostics()
        if log_path is not None:
            print(f"Stage command history: {log_path}")
        app = ZScanApp()
        try:
            app.mainloop()
        finally:
            # Unexpected Tk/mainloop failures must still release device handles.
            if app.camera is not None or app.stage is not None:
                app._close_failed_connection(RuntimeError("Application exited unexpectedly"))


if __name__ == "__main__":
    main()
