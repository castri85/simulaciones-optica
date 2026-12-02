# Igor Z-scan — v0.3.6

## Beam view: color, adjacent profiles and maximum pixel

The image analysis now displays the beam with a horizontal section above it and
a vertical section to its right. Both pass through the brightest corrected pixel,
with dashed lines identifying their sensor coordinates. Profiles are individual
pixel intensities in DN, not integrated projections, and preserve signed dark
subtraction without smoothing.

Beam images use the blue-to-red `turbo` color map with a DN colorbar. Reference,
minimum-integral and maximum-integral images share one scale based on their full
corrected ranges. Each reports the raw maximum and corrected maximum separately;
colors do not alter acquisition values or normalized OA/CA curves.

This applies to the main notebook image section and to images beside curves in
`Analizar_cualquier_carpeta_ZScan.ipynb`, including batches. Rerun its plotting
cell to refresh cached figures. Maxima/section coordinates are also recorded as
`pixel_statistics` in new `imagenes_seleccionadas.json` exports.

## Abrir cualquier carpeta y comparar varias mediciones

Abra `Analizar_cualquier_carpeta_ZScan.ipynb`. En `SESSION_DIR` puede escribir
solo un nombre (`zscan_20261106_171054_8aa81219`), una ruta completa a una sesión
en cualquier ubicación, o su `manifest.json`. Una cadena vacía abre un selector
de carpetas. No hay cantidades fijas de imágenes ni de posiciones Z.

Las últimas dos celdas muestran un catálogo cronológico numerado desde 1 y
analizan el intervalo inclusivo `MEDIDA_INICIAL`–`MEDIDA_FINAL`. Los números
identifican carpetas con imágenes y calibraciones, no posiciones Z. Cada carpeta
usa su propia OA de referencia. Se exporta una figura individual por medición
con tres paneles: OA/OA_ref, CA/OA_ref y CA/OA, junto a las imágenes de referencia,
mínima y máxima integral. Cada carpeta tiene su CSV y figura PNG; también se conserva el CSV conjunto del lote.
El formato editorial sigue SPR: 11,5 × 8,5 pulgadas, 500 dpi (5750 × 4250 px),
DejaVu Sans, etiquetas en negrita y marcas hacia dentro en los cuatro lados.
El tamaño y la resolución son editables en `FIGURE_SIZE_INCHES` y `EXPORT_DPI`.
`SHOW_FIGURES = False` evita mostrar los resultados en el notebook; `SAVE_PNG = True`
guarda cada figura PNG en la carpeta de análisis. La vista de confirmación del ROI sí aparece.
No se exportan formatos vectoriales.
Los fallos de una carpeta se identifican sin perder las demás.
Durante el lote, cada figura se guarda al terminar el análisis de su carpeta,
antes de empezar la siguiente. Se puede mostrar activando `SHOW_FIGURES`.
Durante cada carpeta se muestra el contador de imágenes y una estimación del
tiempo restante. Una interrupción del kernel (botón detener) finaliza el lote
conservando las carpetas terminadas, escribe el resumen de interrupción y muestra
el número de medida desde el cual continuar. La carpeta incompleta se recalcula
cuando se reanuda; no se mezcla una curva parcial con una medición terminada.
Se trabaja en bloques de cinco (`MEASUREMENTS_PER_BLOCK = 5`) y se pregunta
si continuar con el bloque siguiente (`PAUSE_BETWEEN_BLOCKS = True`).

Al principio se define `CA_MODE = "manual"` o `"automatico"` y el radio circular
`CA_RADIUS_PX`. En manual, `CA_CENTER_X` y `CA_CENTER_Y` permiten fijar el centro;
si son `None`, se usa el centro del ROI registrado de la sesión inicial. En automático,
se busca en cada imagen el círculo completo del radio fijado con mayor suma de
intensidad corregida, y se calcula además el centroide ponderado dentro de ese
círculo. Se confirma una sola vez la vista inicial; en automático el centro se
actualiza por imagen, incluso en las referencias de cada carpeta. En manual se
mantienen fijos centro y radio. Se rechaza un círculo que no cabe en el sensor.
El centro del círculo y el centroide local se guardan en `centros_ca_por_imagen.csv`.
El centro de máxima integral y el centroide local son métricas distintas.
El círculo elegido queda registrado en los resultados; no se modifica el manifest
de adquisición. La adquisición original puede tener un ROI rectangular: el círculo
se aplica en este análisis posterior a las imágenes originales.

Cada medición muestra además tres imágenes con la misma escala de cuentas
corregidas: referencia, mínima integral y máxima integral entre sus imágenes
individuales, junto a las curvas. `EXTREMA_INTEGRAL = "oa"` selecciona por sensor completo; `"ca"`
selecciona por el ROI usado en el análisis. Se indican Z, OA, CA y los archivos
exactos en `imagenes_seleccionadas.json`. La escala de visualización es común a las tres imágenes.
El catálogo excluye simulaciones y calibraciones sin barrido. Si hay menos de 40
carpetas, el ejemplo limita explícitamente el extremo final al número disponible.

También puede abrir `Analizar_carpeta_ZScan.bat` para elegir una carpeta con el
explorador, o ejecutar `python Analizar_carpeta_ZScan.py NOMBRE_O_RUTA`.
Los resultados se crean en una carpeta nueva dentro de `analysis_outputs`.
La sección «Video de resultados ya obtenidos» del mismo notebook selecciona un
lote de figuras `transmitancia_vs_z.png` y genera un MP4 en `analysis_outputs/videos`.
Permite seleccionar el intervalo de imágenes, segundos por imagen, FPS y tamaño;
las figuras se ajustan sin recortar. Se guarda `video_manifest.json` con su orden
y procedencia. El video requiere OpenCV (`cv2`) en el kernel de análisis. Si la
sesión fue analizada con `SAVE_PNG = False`, primero genere sus figuras PNG.
Para una medición individual, la carpeta lleva el nombre de muestra registrado
en los metadatos; si falta, lleva la fecha de adquisición. Para un lote se crea
una carpeta con la fecha del análisis bajo `analysis_outputs/lotes_transmitancia`
y dentro se crea una carpeta por nombre de muestra o fecha de adquisición. Los
caracteres no admitidos en Windows se sustituyen por `_`; los nombres repetidos
reciben sufijos `_02`, `_03`, etc., sin sobrescribir análisis anteriores. El
archivo `carpetas_y_errores.json` relaciona cada nombre de salida con la sesión
original.

Desktop interface for one **Thorlabs CS165CU** camera and an **MTS50-Z8** linear stage
controlled by **TDC001 / APT**, with **KDC101 / Thorlabs XA** retained as an
alternative controller backend. The interface is entirely in English and
starts in **Simulation** on first use, then remembers the last connected mode
and hardware serials. Restoring selections never connects or moves equipment.

The settings layout follows the neighboring SPR camera/polarization project:
large action buttons, Dark/Light themes, grouped settings and an image beside the
controls. Camera acquisition still uses the CS165CU TLCamera SDK, not the SPR
project's UC480/DCU adapter. Original scripts outside this interface are preserved.

## Open the interface

On this PC, double-click **`Start_ZScan_Interface.bat`**. It checks the required packages and selects the first usable installation: `C:\Python 3.10\python.exe`, then Anaconda in the user profile, ProgramData, or `C:\Anaconda3`. If `ZSCAN_PYTHON` is set, it is tried first. Each candidate runs with `-E -s` and must pass the dependency checks. The launcher prints the selected executable and keeps the console open on error.

To check selection without opening the interface, run `Start_ZScan_Interface.bat --check`. The SDK package and matching native libraries are necessary for the real camera; checking imports does not connect to the camera or move the stage. The Anaconda setup is newly configured and still requires a physical device test.

The Bash launcher retains its earlier standalone Python 3.10 policy; use the Windows `.bat` for the automatic selection described above.

## Preparation and measurement

1. Select **Simulation** or **Hardware**, choose **TDC001 / APT** in the motor
   controller selector and click **Connect devices**. This PC restores serial
   **83820076** without an automatic connection or Home. **KDC101 / XA** remains
   available for the earlier controller. Previously
   connected hardware serials already appear in the device selectors; **Search
   devices** is optional when changing equipment. Connection verifies the saved
   serials, reads camera controls and starts video.
2. In **Camera / stage**, adjust **Exposure (ms)** and **Gain (dB)** and click
   **Apply settings**. **Read from camera** retrieves actual values and supported
   ranges. An invalid typed value is reported without disconnecting the camera.
3. The camera remains visible alongside settings. **Start video**, **Pause video**
   and **Capture image** control preview; preview images are not calibration files.
   Choose Camera, Background, Reference or Reference minus background to inspect
   the corresponding image. The two lower cards always show the saved calibrations.
4. In **Session / ROI**, select the output folder, optional sample/wavelength and
   closed-aperture ROI. A supplied wavelength must be positive. Click on the image
   to centre the ROI, or edit its pixel coordinates and click **Apply ROI**.
5. In **Background / reference**, block the light and click **Capture background**.
   The median of 20 raw dark frames is the default. Its image and pixel-count
   diagnostics appear in the saved-background card and main image viewer.
6. Restore the light and click **Capture reference here**. This reads the actual
   stationary stage position and captures the illuminated raw image. **No home or
   stage movement is required** for current-position capture. To move first, enable
   **Move to a Z before capturing**, enter a target and home the stage beforehand.
7. For manual positioning, use **Read position**, **Home stage**, **Move to Z** or
   **− Jog / + Jog**. Motion is limited to the controller's reported travel and
   0–50 mm. **STOP** requests an immediate stop and requires home before moving again.
   If home is performed after a reference was prepared, its earlier files are
   retained and the compatible background is copied for a new reference.
8. In **Scan and results**, enter start/end Z, positions, frames per Z and settling
   time. A scan requires home and a positive full-frame OA reference integral.
   Confirm that the travel path is clear, then click **Start measurement**.
   **Stop** retains completed acquisitions; **EMERGENCY STOP** also requires rehoming.

The reference panel explains why capture is unavailable. Video does not repeatedly
lock the reference/background buttons. Calibration can be repeated without manually
resetting the entire program: old sessions are retained. A reference retake reuses
its compatible background in a new folder; a camera setting change requires a new
background. ROI changes retain dark pixels but require a reference for the new ROI.

Stage status refreshes automatically while idle. The movement panel shows decoded
controller flags and the original hexadecimal status bits. An outstanding **homing**
flag blocks another home and reference capture until the controller reports stationary.
Use **STOP** to cancel an outstanding operation.

If an acquisition, controller command, status read or preview fails, the application
finalizes its measurement manifest and attempts to close **both** device handles
before displaying the error. Queued calls from that connection are discarded.
Saved files remain available. Reconnect and capture a new background/reference.
If native Close/Shutdown cannot be confirmed, restart the interface; reconnect is
disabled to prevent opening another handle over the failed connection.

Only one launcher instance per project is allowed. Opening the launcher again
focuses the existing window without creating a second camera/controller connection.
Remembered selections are stored in `%USERPROFILE%\.igor_zscan\devices.json`
(`ZSCAN_STATE_DIR` can select another local directory). No measurement folder
is created until background capture. Previous calibration images are not silently
reused after reconnecting because exposure, lighting and motor state may have changed.

On this PC the KDC101 was observed at 11.5602 mm with status `0x90100303`
(homing and both hard-limit inputs), and STOP returned XA timeout 4 even after a
reported restart. Handle cleanup was verified, but physical movement remains
unverified until the controller/motor connection responds normally. Do not clear
these real SDK bits in software to force home/reference readiness.

The selected root Python is **3.10.0, 32-bit**. Camera, XA and Kinesis native
32-bit DLLs load with this interpreter. A separate read-only APT diagnostic
selects the matching 32-bit FTDI driver and does not load the Kinesis motor DLL.
Close Z-scan and Kinesis before running it:

```powershell
& "C:\Python 3.10\python.exe" -E -s ".\tools\diagnose_stage_apt.py" --serial 27254040
```

The probe sends only hardware-information, position-counter and status-bit requests
and closes its FTDI handle on success or failure. It does not provide a replacement
motor-control backend. APT independently confirmed KDC101 27254040, position counter
399463 and the same `0x90100303` status returned by XA. Kinesis also failed to move
the stage and displayed Moving, Not Homed and both hardware-limit indicators.
The operator subsequently reported that the physical controller buttons did not
move the motor either, then power-cycled the controller again. USB detection
after a restart alone does not verify physical movement. The operator confirmed
that the buttons still produced no motion after this additional restart.
The KDC101 is a recommended controller for the MTS50-Z8; changing the software API
does not change those observed inputs. See the
[Thorlabs stage/controller specification](https://www.thorlabs.com/catalogpages/obsolete/2016/MTS50-Z8E.pdf)
and [APT protocol](https://www.thorlabs.com/Software/Motion%20Control/APT_Communications_Protocol.pdf).

The operator also reports that the stage moved on the first use of this
interface, then became blocked. This timing does not establish the cause: a
previous software command or loaded configuration remains part of the diagnosis.
The reviewed connection path calls XA Open, LoadParams and Enable, but no Home,
Move, parameter-setting or persistence API. Home/Move are explicit operations.
The code uses manufacturer distance conversion in millimetres. No recovery move,
factory reset or parameter rewrite was performed during this audit.

Version 0.2.3 records native requests **before** calling the DLL, native result
codes, absolute targets in millimetres, and changes in raw position/status.
The bounded diagnostic log is `%USERPROFILE%\.igor_zscan\stage_commands.log`
(`ZSCAN_STATE_DIR` also applies). It starts at the next normal application launch;
it cannot reconstruct commands sent before this revision. Keep the application
closed while checking physical controls, and use only one controller application.

## TDC001 / APT controller (0.3.1)

The TDC001 adapter uses APT packets through the installed, architecture-matched
FTDI USB driver. No additional Python package, APT ActiveX control or XA SDK
session is needed for this backend. The existing installed Thorlabs XA directory
supplies the FTDI DLL. Camera dependencies and root Python 3.10 remain the same.
The motor profile remains **MTS50-Z8**, 34304 encoder counts/mm and 0–50 mm.

Connection reads controller identity and the TDC001-specific DC status packet.
It never homes, moves, changes tuning, selects a different actuator or writes
EEPROM. Home/Move enable the channel if needed, then run as explicit operator
actions. A stationary reference requires neither Home nor Enable. Stop is
confirmed with status reads; errors still close both device handles.

Status decoding follows TDC001-specific applicability: `0x4000` is not treated
as a fault, and the controller's valid homed flag is honored after reconnect.
The USB FTDI serial and the hexadecimal APT information ID are logged separately.

A serialized ACK-only heartbeat and per-response acknowledgements keep the APT
USB session alive, including during long camera exposures. Commands and changed
raw position/status are written to the existing stage diagnostic log. New session
metadata records the controller backend, serial and stage profile.

Version 0.3.1 fixed a legacy TDC001 response header and its device-specific
status map. On 2026-10-06, the actual controller was read repeatedly, homed,
moved from 0 to 1 mm and returned to 0; its final state was stationary and homed.
The selected USB serial is **83820076**; its APT information packet reports
`0x83000001`, which is logged separately.

Three raw 1440×1080 camera frames were acquired at 1 s and 0 dB. Their maximum
counts were 71–76 of 1023, so the camera transferred images but no illuminated
beam appeared. These are hardware-validation captures, not a scientific
background, reference or scan. See the [preview](measurements/hardware_check_20261006_163047_TDC001_83820076/frame_01_initial_01_z-0.0000mm_preview.png)
and raw arrays/metadata in that folder.

To repeat a stationary hardware capture under the root Python, close the GUI and run:

```powershell
& "C:\Python 3.10\python.exe" -E -s .\tools\acquire_tdc_camera_check.py `
  --camera-serial 29981 --stage-serial 83820076 --return-mm 0 `
  --exposure-ms 1000 --frames 3
```

The tool saves raw arrays, display previews and metadata under `measurements`;
it labels them as hardware checks and does not create calibration data.

Run the read-only status check with Z-scan closed:

```powershell
& "C:\Python 3.10\python.exe" -E -s .\tools\check_tdc001.py --serial 83820076
```

See `TDC001_INTEGRATION.md` for protocol sources and `DEVELOPMENT_NOTES.md` for
implementation details. Historical KDC101 observations above remain part of the
record; the TDC001 behavior above was verified separately.

## Display and scientific quantities

The default image scale is fixed to the sensor bit depth, so changes in exposure
remain visible. **Auto display scale** is optional and affects visualization only.
Image captions include raw pixel minimum/mean/maximum, actual exposure, gain and
saturation. Live OA/CA diagnostics subtract the saved background when available.

For every frame, background subtraction uses **signed floating-point values**.
Open aperture `OA` sums the full sensor; closed aperture `CA` sums the same fixed
ROI in every image. **Both integrals use the OA of the single illuminated
reference image as denominator:** `OA / OA_ref` and `CA / OA_ref`. The saved
`t_oa` and `t_ca` CSV columns contain those respective values; `t_ca` no longer
means `CA / CA_ref`. Their ratio is `CA / OA` at each Z. CA is the integrated
background-corrected intensity inside the ROI, not its geometric area. The
plot uses separate vertical axes because CA is generally much smaller than OA.
These are camera-count ratios, not absolute optical transmittance or fitted
nonlinear coefficients.

**Saturation is a visual warning only; it never stops the experiment.** The
persistent indicator turns red as soon as one raw sensor pixel reaches the ADC
maximum (1023 for a 10-bit CS165CU, despite its uint16 storage). It shows the
pixel count, percentage to six decimal places and raw peak/ADC limit. It returns
to normal on the next unclipped frame. This works during preview, background,
reference and scan acquisition and remains visible on every tab.

Detection uses the full raw sensor before background subtraction or display
scaling, including pixels outside the CA ROI. White pixels created only by Auto
display scale do not trigger it. Saved reference and corrected-reference captions
also highlight clipping in the original reference. Saturated scan points are
marked red in the saturation plot. Raw frames and their diagnostics remain saved;
saturated signals can distort the camera-count ratios. The former Stop on
saturation option and its 0.1% cutoff have been removed.

## Saved files and preservation

Every calibration/measurement uses a distinct `zscan_YYYYMMDD_HHMMSS_...` folder:

- `manifest.json`: version, settings, sample, wavelength, ROI, scan plan, status,
  reference position and, for completed scans, observed OA/CA extrema.
- `background.npy` / `.json`: median dark pixels and acquisition conditions.
- `reference.npy` / `.json`: raw illuminated pixels, actual position, metrics and
  capture mode (`current_position` or `move_to_z`).
- `raw/`: individual raw scan frames without RGB or 8-bit conversion.
- `frames.csv`: one row per acquired frame with requested/actual Z, diagnostics,
  the raw NPY path and (when enabled) the optional PNG path.
- `points.csv`: one row per Z, averages, standard deviations and standard errors.

PNG copies are optional in **Settings → Session details** and are off by default
to limit storage. When selected before capturing the background, 16-bit grayscale
copies of the background, reference and each scan frame are saved in `png/`.
Raw NPY arrays are always retained for analysis; the background PNG rounds the
floating-point median to the nearest uint16 sensor value.

Backgrounds reused for a reference/ROI revision record their source session and
original capture time. Earlier files are never overwritten. Partial scans remain
saved after stopping or errors. Extrema are descriptive; no physical model is fitted.

## Offline image analysis notebook

Open **Notebook_de_analisis_ZScan.ipynb** and select the kernel
**Igor Z-scan (root Python 3.10)**. On this PC that kernel runs
`C:\Python 3.10\python.exe -E -s`; it never falls back to Anaconda or AppData
Python. Run **Configure_Analysis_Kernel.bat** on another computer to install
the optional notebook dependencies and register the matching root interpreter.
The acquisition launcher and hardware SDK requirements are unchanged.

The notebook is entirely in English and includes editable controls at the top:

- `SESSION_DIR = None` selects the newest complete scan containing images.
  Set an explicit session folder to inspect a stopped/error/partial scan.
- The saved CA rectangle is used by default; `ROI_OVERRIDE` enables an explicitly
  exploratory ROI without changing acquired images, calibrations or CSVs.
- Circle radius, relative-axis baseline size, example image, partial-point
  inclusion, PNG fallback and exports are independently configurable.

The first figure reproduces the interface's four graphs: OA/OA_ref and
CA/OA_ref, CA/OA, full-sensor centroid X/Y and worst raw saturation per Z.
Further figures show individual-frame intensity and mean/SEM, centroid
displacement, a centroid-following circle, background/raw/corrected images,
CA zoom, horizontal/vertical profiles and image timing/saturation.
The layout and fixed first-20 baseline axes follow the SPR camera notebooks;
Igor's full-sensor OA, fixed CA and full-sensor centroid definitions are preserved.

Every image is recomputed using the same photometry and point reduction as the
interface, then compared numerically with its saved CSVs. Images are streamed,
not stacked, to limit memory use on the 32-bit acquisition PC. NPY is authoritative,
especially the fractional median background; fallback to original 16-bit PNG
frames requires an explicit option. Missing images fail clearly by default,
and an explicit skip is recorded. Saturated frames are always retained.

Each execution exports into a new folder under
`analysis_outputs/<session>/zscan_analysis_v2/<timestamp>/`: six PNG figures,
recomputed CSVs, numerical comparisons and `analysis.json` with settings and
source/software provenance. Originals are never overwritten. The delivered
notebook includes historical outputs from the complete
`zscan_20261030_154213_f42d8662` session (400 images / 80 positions), produced
under the former CA_ref convention. Re-run the notebook to recalculate the
plots with the new OA_ref denominator. Old session files are never rewritten;
offline analysis flags their older/unknown policy and does not compare the
incompatible recorded `t_ca`/`ratio` columns.

For reproducible command-line notebook execution with the same registered kernel:

```powershell
& "C:\Python 3.10\python.exe" -E -s tools\execute_analysis_notebook.py
```

The commented notebook template is maintained in
`tools/build_analysis_notebook.py`; rebuilding clears previous notebook outputs,
while previous exported analysis folders are preserved.

## Hardware setup

Install the manufacturer's drivers, **Thorlabs XA** and **Thorlabs TLCamera Python
SDK** into the same interpreter used to run the app. This PC's local SDK package is:

`SPR/NEW INTERFACE/Scientific Camera Interfaces/SDK/Python Toolkit/thorlabs_tsi_camera_python_sdk_package.zip`

Extract it and install the inner `thorlabs_tsi_sdk-0.0.8` folder with the selected
root Python 3.10 interpreter using `-E -s -m pip install`. Standard Python
dependencies are in `requirements.txt`. Install them with:

```powershell
& "C:\Python 3.10\python.exe" -E -s -m pip install -r requirements.txt
```
The wrapper is a local manufacturer package and is not included in that file.

The camera adapter locates native DLLs in the neighboring Scientific Camera Interfaces
installation and selects `Native_32_lib` or `Native_64_lib` from Python's architecture.
A different folder may be selected with `THORLABS_TSI_DLL_DIR` (it must contain
`thorlabs_tsi_camera_sdk.dll`). XA uses its installed `Win32` or `x64` library under
`C:\Program Files (x86)\Thorlabs XA`; `THORLABS_XA_DLL_PATH` can override the DLL path.
Both architectures are present on this PC; root Python currently uses the
32-bit versions. Verified packages are NumPy 1.26.4, Matplotlib 3.7.5,
Pillow 12.3.0 and the local Thorlabs wrapper 0.0.8. Two real CS165CU image
captures and reconnections succeeded under root Python; no motor command was
issued during the runtime migration.

Camera 29981 and KDC101 27254040 were connected during the 0.2.0 hardware checks
without commanding motor movement. New preparation and layout tests use simulated
devices. Physical homing, scan travel and optical reference acquisition still need
operator validation on the mounted experiment. Velocity, acceleration and backlash
are not overwritten; review the controller's existing settings before a real scan.

## Development and history

Read `CHANGELOG.md` for changes since 0.1.0 and `DEVELOPMENT_NOTES.md` for interpreter,
SDK lifetime, threading, calibration and preservation rules. Version 0.2.2
passed 45 hardware-free regression tests under root Python 3.10. The code comments explain
why the SDK is shared, why preview does not lock controls, and how calibration revisions
preserve prior images. Run the regression suite with the selected interpreter:

```powershell
& "C:\Python 3.10\python.exe" -E -s -m unittest discover -s tests -v
```
