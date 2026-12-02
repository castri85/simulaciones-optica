# Change log

## 0.3.6 — 2026-11-09

- Add horizontal and vertical pixel sections adjacent to the beam in the image
  analysis notebooks, standalone reference/minimum/maximum views and combined
  transmittance/image figures. Align their coordinates with the beam and locate
  both cuts through its brightest background-corrected pixel.
- Replace grayscale beam display with a blue-to-red turbo map and DN colorbars.
  Use a common full corrected intensity range across comparison images.
- Annotate raw and corrected pixel maxima separately, including section
  coordinates, and retain these statistics in new selected-image JSON exports.
- Preserve current notebook selections, circle/ROI controls, batch prompts,
  normalized photometry, acquired data and previous output folders.
- Add regressions for real pixel sections versus sums, signed counts, distinct
  raw/corrected maxima, coordinate alignment and consistent color scales.
- Pass all 26 affected offline tests with root Python 3.10; validate both
  notebook schemas and render the edited notebook cell and comparison layouts
  against real saved NPY data. No hardware was opened.

## 0.3.5 — 2026-11-06

- Divide both background-corrected integrated signals (full-frame OA and fixed-ROI CA)
  by the OA integral of the single initial illuminated reference image.
- Keep the existing `t_oa`/`t_ca` CSV fields, but make `t_ca = CA/OA_ref` and
  `ratio = CA/OA`. Record the normalization policy in every new session.
- Update acquisition and offline plots/labels, use separate OA/CA vertical axes,
  and mark pre-change sessions so offline reanalysis does not compare incompatible
  stored CA ratios or modify original acquisitions.

## 0.3.4 — 2026-10-30

- Add an English image-analysis notebook following the SPR reference notebooks'
  organization, with the four Igor interface plots plus spatial/circle analysis,
  per-frame variability, images/CA zoom, signed profiles and timing diagnostics.
- Stream original images, preserve signed dark subtraction, reuse common
  analysis.py photometry and per-Z reduction, and compare reconstructed values
  with acquisition CSVs. Keep saturated and partial data explicitly identified.
- Export exclusively to new analysis folders with CSVs, PNGs and provenance.
  Support exploratory ROI changes, strict missing-image checks and optional
  original 16-bit PNG frame fallback; retain the exact NPY background.
- Add optional notebook dependencies and an explicit root-Python kernel setup.
  Register Igor Z-scan (root Python 3.10) using C:\Python 3.10\python.exe -E -s.
  Acquisition still uses its existing launcher and hardware adapters.
- Execute all notebook cells on 400 real saved images / 80 positions from
  zscan_20261030_154213_f42d8662. Reproduce all 40 compared field/scope results
  exactly (zero numerical mismatches and maximum absolute difference zero).
  Save six inline figures and independent analysis exports without opening devices.
- Pass all 75 offline regression tests using root Python 3.10; validate the
  executed notebook schema, all code cells and its explicit kernel command.

## 0.3.3 — 2026-10-30

- Share raw saturation detection between frame analysis and visualization. Use
  the camera ADC depth (10-bit CS165CU: 1023 DN), independently of uint16 storage,
  background correction, CA ROI and display stretching.
- Show a persistent red, nonmodal alert for even one clipped sensor pixel, with
  count, percentage and peak/ADC limit. Return to normal on an unclipped frame.
  Inspect raw background frames as well as preview, reference and scan images.
- Highlight clipped saved-reference captions, including the corrected-reference
  view, and mark saturated scan points red in the diagnostic plot.
- Remove saturation-triggered scan termination and saturated-reference gating.
  Saturation never stops acquisition or closes devices; retain raw images and
  per-frame/point saturation diagnostics. Record the warning-only policy in
  session metadata. Manual Stop and genuine device-error handling remain active.
- Add offline regressions for ADC depths, single-pixel clipping outside the ROI,
  raw versus corrected/stretched data, both themes, and a complete saturated
  reference/scan with CSV preservation. Use root Python 3.10; no hardware opened.
- Pass all 69 tests with `C:\Python 3.10\python.exe -E -s -m unittest discover -s tests -v`.

## 0.3.2 — 2026-10-06

- Add an optional, remembered setting to export 16-bit grayscale PNG copies of
  the background, reference and every scan frame. It is off by default; raw NPY
  arrays remain the analysis source, and frame CSV rows link to both formats.
- Record the selected export formats in each session manifest and lock the PNG
  choice after background capture so a session uses one consistent setting.
- Verify optional PNG pixel preservation, rounded background medians, CSV paths,
  and the PNG-off default with offline simulated-camera tests.

## 0.3.1 — 2026-10-06

- Accept the TDC001's legacy USB response endpoint and decode status using the
  bits that apply to this controller; reserved status bits no longer block it.
- Honor a verified controller homed bit after reconnect and allow the unreferenced
  position to travel during the bounded Home sequence. Motion targets stay within
  the MTS50-Z8 0–50 mm profile.
- Verify the real TDC001 connection, Home, 1 mm move and return to 0 mm. The final
  state was stationary and homed; camera and FTDI handles were closed afterward.
- Verify the production Tk interface connects the remembered CS165CU/TDC001,
  displays a real 1440×1080 preview frame and then closes both handles cleanly.
- Save three raw CS165CU frames at 1000 ms / 0 dB. Their maximum was 71–76 of 1023,
  so image transfer worked but no illuminated beam appeared in the captures.
- Add hardware-acquisition and stop-if-moving helpers and record the real-device
  results and remaining optical setup requirement in the project notes.

## 0.3.0 — 2026-10-05

- Add TDC001/APT USB motor backend for the MTS50-Z8, using the installed FTDI
  driver with root Python 3.10, 32-bit. Retain KDC101/XA as a selectable backend.
- Restore the requested controller type and serial 83820076 without searching
  or automatically opening/homing. Record backend and stage profile in manifests.
- Implement TDC001 identity/DC status, explicit Home/Move, channel Enable when
  needed for those actions, Stop confirmation and FTDI cleanup. Connect and
  stationary reference capture send no motion or parameter-setting commands.
- Add periodic ACK-only USB keep-alive, packet validation, controller-error
  reporting and exact counts/mm conversion; preserve existing motion guards,
  cancellation, calibrated image preservation and camera SDK lifetime.
- Add protocol, lifecycle, selector and TDC calibration regressions. Hardware
  enumeration found 83820076, but identity reads timed out; physical movement
  through the new adapter remains unverified. All probe handles closed, and no
  real Enable/Home/Move/Stop was sent during integration.
- Preserve previous source and per-PC device state in the workspace backup;
  document the driver migration and distinguish simulator tests from hardware.
- Pass the complete 60-test regression suite, plus the subsequent native-close
  failure regression and affected controller/UI/preference tests. Inspect the
  simulated UI at both supported window sizes.

## 0.2.3 — 2026-10-02

- Pause further hardware diagnosis at the operator's request. Save the attempted
  checks, initial-movement clarification and next evidence to seek in
  `HARDWARE_DIAGNOSIS.md`.

- Record the operator's clarification: the stage initially moved with this
  interface, then became blocked. Subsequent failures through Kinesis and manual
  buttons do not exclude a previous software/configuration trigger.
- Audit Connect/Home/Move/Stop against the reference adapter and installed XA
  header. Connect does not call Home or Move, motion uses SDK millimetre
  conversion, and the adapter does not explicitly write or persist motor tuning,
  travel or limit-switch parameters. The cause remains unresolved.
- Add bounded per-user native-command logs with requests written before calls,
  return codes, targets and raw status/position changes. Keep commands and
  controller safeguards unchanged; perform no recovery motion or settings reset.
- Pass 9 targeted hardware-free stage/diagnostic tests, including recorded STOP
  timeout evidence and absence of motion/parameter persistence on Connect.
  Keep the 45-test 0.2.2 runtime baseline in its release entry.

## 0.2.2 — 2026-10-02

- Switch Windows and Bash launchers to standalone root Python 3.10 with `-E -s`.
  Reject Anaconda, AppData interpreters, external standard libraries and missing
  runtime isolation flags. Check GUI and camera dependencies before opening Tk.
- Complete the root Python 3.10.0 32-bit installation with matching official,
  signed library/Tk components while preserving its existing executables.
  Install all application packages and the local camera SDK into that root.
- Constrain NumPy below 2 for the installed 32-bit scientific dependencies and
  compatibility with the SPR reference application.
- Update the reference camera project's per-PC interpreter preference from
  `py -3.10-32` (currently resolving to AppData) to explicit root Python with
  `-E -s`. Preserve its shared project source files and back up the preference.
- Pass 45 hardware-free regressions, the Windows launcher check, dependency
  consistency checks and import of the SPR reference GUI under root Python.
  Git Bash is unavailable on this PC, so Bash execution remains unverified.
- Verify two real CS165CU captures and reconnections under root Python 32-bit
  (1440×1080, uint16). Verify matching 32-bit XA and Kinesis DLLs load without
  opening a motor connection or issuing motion commands.
- Record that Kinesis and the physical controller buttons also failed to move
  the motor. Another operator power cycle restored reported connection, but
  the operator confirmed that the buttons still produced no movement afterward. Keep device fault,
  homing and limit checks; this runtime migration does not fix that diagnosis.

## 0.2.1 — 2026-10-02

- Remember the last connected backend and hardware serials in per-user local state.
  Restore device selector entries without searching, opening handles or creating
  measurement folders. Connect still verifies that the selected equipment exists.
- Add a Windows named-mutex guard to the application entry point. A second launch
  focuses the existing Z-scan window and exits before opening an SDK.
- Serialize acquisition, preview and idle stage-status reads on the same executor.
  Refresh stage position/state automatically; invalidate queued work from failed
  or disconnected connections so it cannot call a released device.
- Finalize pending manifests and close both device handles before reporting
  operational errors, including reference/background, home/move, preview, stage
  polling and emergency-stop failures. Preserve the original error and cleanup
  diagnostics. A failed native Close/Shutdown requires application restart.
- Always attempt XA Close and Shutdown even when STOP times out. Stop reported
  motion on close, including a pending homing flag inherited from an earlier
  connection. Do not resend an already failed STOP during the same cleanup.
- Display exact manufacturer status bits and decoded motion/limit/fault details.
  Preserve the official fault masks instead of weakening hardware checks.
- Add background cancellation and use the cancellation event for home.
- Accept all preparation-finalization reasons in SessionStore. Earlier reference,
  ROI and home revisions previously logged a finalization error and left their
  old manifests unfinished despite preserving their image files.
- Validate 40 hardware-free tests, including failure cleanup before dialogs,
  reconnection, queued-call cancellation, stale stage-state recovery, native
  stop/close failure handling, remembered selections and single-instance release.
- Hardware diagnosis: KDC101 27254040 reported 11.5602 mm / `0x90100303`
  (homing, clockwise and counterclockwise hard limits). STOP returned timeout 4;
  the same state persisted after the operator reported a controller restart.
  No physical home or move was commanded during this revision. Camera acquisition
  and controller handle closure are checked separately from physical motor motion.
- Added a read-only APT/FTDI diagnostic independent of XA. Confirmed the same
  hardware serial, position counter 399463 and `0x90100303` bits; this reproduces
  the unresolved controller state through a second communication API.
- Verified two real CS165CU acquisitions and reconnections in one native SDK
  session (1440×1080, uint16, 10-bit); both camera handles closed successfully.

## 0.2.0 — 2026-10-02

### Settings, camera and preparation

- Rebuilt the settings workspace using the palette, action colours, larger buttons,
  grouped controls and resizable image layout of the SPR polarization interface.
  The SPR project is a visual/workflow reference; its DCU/UC480 camera bindings are
  not suitable replacements for the CS165CU TLCamera SDK.
- Converted all application labels, dialogs, progress messages and validation
  messages to English. Added Dark and Light themes and scrolling settings groups.
- Placed the camera image beside settings. Added persistent saved background and
  reference thumbnails, raw minimum/mean/maximum counts, exposure, gain, saturation
  and background-corrected OA/CA diagnostics. The source selector also displays
  the saved reference minus background. Fixed sensor scale is the default;
  optional autoscaling changes display pixels only.
- Added camera-reported exposure/gain ranges, Read from camera and Apply settings.
  Invalid typed values no longer disconnect a healthy camera.
- Refreshed SDK device discovery before opening a manually entered serial, and
  made frame polling account for supported exposures longer than the usual timeout.
- Added absolute movement, positive/negative jog, position reading, home and stop.
  Travel limits, fault checks and homing requirements remain enforced for movement.
- Separated preview acquisition from the operation-busy state: video no longer
  repeatedly disables the background/reference buttons.
- Made current-position reference capture the default. It reads the stage position
  without issuing a motor command or requiring home. Moving before capture is an
  explicit option. Reference sidecars record `current_position` or `move_to_z`.
- Made readiness explanations visible beside the reference button. Wavelength is
  optional during preparation; a supplied value must be finite and positive.
- Allowed background/reference retakes and ROI editing. Old sessions are finalized
  and retained. Retaking a reference or changing its ROI copies the compatible
  background into a new session; changing camera settings requires new dark frames.
- Retained default saturation stopping and added an explicit user-selectable policy.
  Raw saturation diagnostics are saved regardless of this choice.

### Hardware fixes leading to this release

- Installed the local Thorlabs TLCamera Python wrapper 0.0.8 for Anaconda on this PC.
- Verified that both the camera toolkit and Thorlabs XA provide native 32-bit and
  64-bit DLLs. Anaconda is 64-bit and uses the 64-bit libraries.
- Reproduced error 1004 when discovery closed the native SDK and connection reopened
  it in the same process. Reused one SDK session through discovery, connection and
  reconnection; camera handles still close normally and the SDK closes at exit.
- Accepted the controller's `MTS50Z8` product identifier as the same exact model as
  `MTS50-Z8`, retaining linear-motion, millimetre and travel-limit validation.
- Verified camera connection/reconnection and KDC101 connection without commanding
  stage movement. Added hardware-free regressions for both fixes.

### Launching, versioning and context

- Added Bash (`Start_ZScan_Interface.sh`) and Windows (`Start_ZScan_Interface.bat`)
  launchers, explicitly selecting Anaconda and rejecting the excluded AppData Python.
  Both support `--check`; the Python entry point supports `--version`.
- Added a shared `zscan/version.py`, following the reference project's convention.
  Version appears in the window title/header and new measurement metadata.
- Added developer context and regression tests for preparation, file preservation,
  current-position reference, camera changes, homing and video/button availability.

### Validation

- Passed 25 automated analysis, camera lifecycle, preparation UI, stage-policy,
  storage and measurement-workflow tests with Anaconda.
- Visually checked settings and saved-image views at 1450×920 and 1180×760.
- Tested the Windows launcher's interpreter/version check. The Bash launcher was
  created for Git Bash/MSYS; no Bash runtime was available on this PC to execute it.
- Read the physical CS165CU's exposure range (0.064–26843.418 ms), gain range
  (0–48 dB) and captured a 1440×1080 uint16 raw frame with Anaconda.
- The new reference/preparation/motion-policy checks use simulated devices. No
  physical homing, scan travel or dark/illuminated calibration was commanded here.

## 0.1.0 — original baseline

- Tkinter Z-scan interface for one CS165CU and one KDC101/MTS50-Z8.
- Full-frame open aperture and fixed digital-ROI closed aperture, signed dark-frame
  subtraction, separate reference normalization and incremental raw/CSV storage.
- Simulated devices and a hardware adapter; automatic measurements required home,
  saved background and an illuminated reference.
- Original scripts outside `zscan_interface` were preserved.

The 0.2.0 hardware notes above document fixes made after this baseline. There was
no separately published 0.1.1 release in this working copy.
